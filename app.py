#!/usr/bin/env python3
"""Local web application server for Splitter for Gemini Notebook."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
import zipfile
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional

from splitter.engine import SplitOptions, result_to_dict, sanitize_base_name, split_file

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
# No output folder chosen -> a new folder is created on the Desktop for each job
DEFAULT_OUTPUT_ROOT = Path.home() / "Desktop"
GEMINI_NOTEBOOK_URL = "https://notebook.google.com/"


@dataclass
class JobState:
    job_id: str
    status: str = "queued"  # queued | uploading | running | completed | error
    progress: float = 0.0
    message: str = "待機中..."
    output_dir: str = ""
    result: Optional[dict] = None
    error: Optional[str] = None
    temp_upload_path: Optional[Path] = None
    created_at: float = field(default_factory=time.time)


JOBS: Dict[str, JobState] = {}
JOBS_LOCK = threading.Lock()


def _update_job(job_id: str, **kwargs) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        for k, v in kwargs.items():
            setattr(job, k, v)


def _get_job_snapshot(job_id: str) -> Optional[dict]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        return {
            "job_id": job.job_id,
            "status": job.status,
            "progress": round(job.progress, 4),
            "message": job.message,
            "output_dir": job.output_dir,
            "result": job.result,
            "error": job.error,
        }


def _make_output_dir(base_name: str, custom_parent: Optional[str] = None) -> Path:
    parent = Path(custom_parent).expanduser() if custom_parent else DEFAULT_OUTPUT_ROOT
    parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    # Several files in one batch can share a name and start within the same second:
    # never reuse a folder, or their parts would overwrite each other.
    n = 1
    while True:
        out_dir = parent / (f"{base_name}_{stamp}" if n == 1 else f"{base_name}_{stamp}_{n}")
        try:
            out_dir.mkdir()
            return out_dir
        except FileExistsError:
            n += 1


def _run_split_worker(
    job_id: str,
    input_path: Path,
    output_dir: Path,
    options: SplitOptions,
    original_filename: str,
    cleanup_input: bool = False,
) -> None:
    try:
        _update_job(job_id, status="running", progress=0.05, message="ファイルを解析中...")

        def on_progress(pct: float, msg: str) -> None:
            _update_job(job_id, progress=pct, message=msg)

        res = split_file(
            input_path=input_path,
            output_dir=output_dir,
            options=options,
            original_filename=original_filename,
            progress_cb=on_progress,
        )
        _update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="分割が完了しました",
            result=result_to_dict(res),
        )
    except Exception as exc:
        _update_job(
            job_id,
            status="error",
            progress=0.0,
            message="エラーが発生しました",
            error=str(exc),
        )
    finally:
        if cleanup_input and input_path.exists():
            try:
                input_path.unlink()
                if input_path.parent.name.startswith("nlm_upload_"):
                    shutil.rmtree(input_path.parent, ignore_errors=True)
            except OSError:
                pass


def _parse_options(payload: dict) -> SplitOptions:
    return SplitOptions(
        max_mb=float(payload.get("max_mb", 180.0)),
        max_words=int(payload.get("max_words", 450_000)),
        enforce_word_limit=bool(payload.get("enforce_word_limit", True)),
        convert_for_notebooklm=bool(payload.get("convert_for_notebooklm", True)),
        preserve_csv_header=bool(payload.get("preserve_csv_header", True)),
        add_part_header=bool(payload.get("add_part_header", True)),
    )


def _pick_macos_files() -> List[str]:
    lines = [
        'set picked to choose file with prompt "Gemini Notebook用に分割するファイルを選択してください（複数可）" with multiple selections allowed',
        'set out to ""',
        "repeat with f in picked",
        "set out to out & POSIX path of f & linefeed",
        "end repeat",
        "return out",
    ]
    args = ["osascript"]
    for line in lines:
        args += ["-e", line]
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.splitlines() if p.strip()]


def _pick_macos_folder() -> Optional[str]:
    script = 'POSIX path of (choose folder with prompt "分割ファイルの保存先フォルダを選択してください")'
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _file_info(p: Path) -> dict:
    size = p.stat().st_size if p.exists() else 0
    return {
        "path": str(p),
        "filename": p.name,
        "size_bytes": size,
        "size_mb": round(size / (1024 * 1024), 2),
    }


class SplitterRequestHandler(BaseHTTPRequestHandler):
    server_version = "GeminiNotebookSplitter/1.0"

    def log_message(self, format: str, *args) -> None:
        # Suppress noisy per-poll logs
        if args and "/api/jobs/" in str(args[0]):
            return
        super().log_message(format, *args)

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 2 * 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            index_file = WEB_DIR / "index.html"
            if not index_file.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html not found")
                return
            content = index_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/defaults":
            self._send_json(HTTPStatus.OK, {
                "default_output_root": str(DEFAULT_OUTPUT_ROOT),
                "max_mb": 180,
                "max_words": 450000,
            })
            return

        if path.startswith("/api/jobs/"):
            job_id = path[len("/api/jobs/"):].strip("/")
            snap = _get_job_snapshot(job_id)
            if not snap:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "ジョブが見つかりません"})
                return
            self._send_json(HTTPStatus.OK, snap)
            return

        if path.startswith("/api/download/"):
            parts = path[len("/api/download/"):].split("/", 1)
            if len(parts) != 2:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            job_id, raw_name = parts[0], urllib.parse.unquote(parts[1])
            snap = _get_job_snapshot(job_id)
            if not snap or not snap.get("output_dir"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            out_dir = Path(snap["output_dir"]).resolve()
            target = (out_dir / Path(raw_name).name).resolve()
            if target.parent != out_dir or not target.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._stream_file_download(target, target.name)
            return

        if path.startswith("/api/download-zip/"):
            job_id = path[len("/api/download-zip/"):].strip("/")
            snap = _get_job_snapshot(job_id)
            if not snap or not snap.get("result"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            out_dir = Path(snap["output_dir"])
            zip_name = f"{out_dir.name}.zip"
            tmp_zip = Path(tempfile.gettempdir()) / f"{job_id}_{zip_name}"
            try:
                with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for part in snap["result"]["parts"]:
                        p = Path(part["path"])
                        if p.exists():
                            zf.write(p, arcname=p.name)
                self._stream_file_download(tmp_zip, zip_name)
            finally:
                if tmp_zip.exists():
                    try:
                        tmp_zip.unlink()
                    except OSError:
                        pass
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def _stream_file_download(self, file_path: Path, download_name: str) -> None:
        size = file_path.stat().st_size
        ctype, _ = mimetypes.guess_type(download_name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        encoded_name = urllib.parse.quote(download_name)
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}")
        self.end_headers()
        with file_path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/pick-file":
            picked = _pick_macos_files()
            self._send_json(HTTPStatus.OK, {
                "cancelled": not picked,
                "files": [_file_info(Path(p)) for p in picked],
            })
            return

        if path == "/api/pick-folder":
            picked = _pick_macos_folder()
            self._send_json(HTTPStatus.OK, {
                "cancelled": picked is None,
                "path": picked,
            })
            return

        if path == "/api/open-finder":
            data = self._read_json_body()
            target = data.get("path", "")
            p = Path(target).expanduser()
            if not p.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "フォルダが見つかりません"})
                return
            subprocess.Popen(["open", str(p)])
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/open-notebook":
            # Fixed URL only: opens the user's default browser, sends no files.
            subprocess.Popen(["open", GEMINI_NOTEBOOK_URL])
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/split-local":
            data = self._read_json_body()
            local_path_str = data.get("path", "").strip()
            if not local_path_str:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "ファイルパスが指定されていません"})
                return
            input_path = Path(local_path_str).expanduser()
            if not input_path.is_file():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"ファイルが見つかりません: {input_path}"})
                return

            options = _parse_options(data)
            base_name = sanitize_base_name(input_path.name)
            custom_out = data.get("output_parent") or None
            out_dir = _make_output_dir(base_name, custom_out)

            job_id = uuid.uuid4().hex
            with JOBS_LOCK:
                JOBS[job_id] = JobState(job_id=job_id, status="queued", output_dir=str(out_dir))

            t = threading.Thread(
                target=_run_split_worker,
                args=(job_id, input_path, out_dir, options, input_path.name, False),
                daemon=True,
            )
            t.start()
            self._send_json(HTTPStatus.ACCEPTED, {"job_id": job_id, "output_dir": str(out_dir)})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/split-upload":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "空のアップロードです"})
            return

        raw_filename = urllib.parse.unquote(self.headers.get("X-Filename", "uploaded_file"))
        orig_name = Path(raw_filename).name or "uploaded_file"

        opts_header = self.headers.get("X-Split-Options", "{}")
        try:
            opts_dict = json.loads(urllib.parse.unquote(opts_header))
        except json.JSONDecodeError:
            opts_dict = {}

        options = _parse_options(opts_dict)
        base_name = sanitize_base_name(orig_name)
        custom_out = opts_dict.get("output_parent") or None
        out_dir = _make_output_dir(base_name, custom_out)

        tmp_dir = Path(tempfile.mkdtemp(prefix="nlm_upload_"))
        tmp_path = tmp_dir / orig_name

        job_id = uuid.uuid4().hex
        with JOBS_LOCK:
            JOBS[job_id] = JobState(
                job_id=job_id,
                status="uploading",
                progress=0.0,
                message="ファイルを受信中...",
                output_dir=str(out_dir),
                temp_upload_path=tmp_path,
            )

        remaining = length
        try:
            with tmp_path.open("wb") as out_f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    out_f.write(chunk)
                    remaining -= len(chunk)
        except Exception as exc:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            _update_job(job_id, status="error", error=f"受信中にエラーが発生しました: {exc}")
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        t = threading.Thread(
            target=_run_split_worker,
            args=(job_id, tmp_path, out_dir, options, orig_name, True),
            daemon=True,
        )
        t.start()
        self._send_json(HTTPStatus.ACCEPTED, {"job_id": job_id, "output_dir": str(out_dir)})


def find_available_port(preferred: int = 8765) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    parser = argparse.ArgumentParser(description="Splitter for Gemini Notebook Web App")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    port = find_available_port(args.port)
    url = f"http://127.0.0.1:{port}"
    server = ThreadingHTTPServer(("127.0.0.1", port), SplitterRequestHandler)
    print(f"Splitter for Gemini Notebook running at {url}", flush=True)

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    main()
