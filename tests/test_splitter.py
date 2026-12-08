"""Automated test suite for Splitter for Gemini Notebook."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import time
import unittest
import urllib.parse
import wave
import zipfile
from pathlib import Path
from typing import Dict, Tuple

from app import JOBS, SplitterRequestHandler
from splitter.engine import SplitOptions, split_file


class _FakeServer:
    pass


def _invoke_handler(
    method: str,
    path: str,
    body: bytes = b"",
    headers: Dict[str, str] | None = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """Invoke SplitterRequestHandler in-memory without opening TCP sockets."""
    raw_headers = dict(headers or {})
    if body and "Content-Length" not in raw_headers:
        raw_headers["Content-Length"] = str(len(body))

    handler = SplitterRequestHandler.__new__(SplitterRequestHandler)
    handler.requestline = f"{method} {path} HTTP/1.1"
    handler.request_version = "HTTP/1.1"
    handler.command = method
    handler.path = path
    handler.headers = raw_headers  # type: ignore[assignment]
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.client_address = ("127.0.0.1", 0)
    handler.server = _FakeServer()  # type: ignore[assignment]

    status_box = {"code": 200}
    resp_headers: Dict[str, str] = {}

    def send_response(code: int, message: str | None = None) -> None:
        status_box["code"] = code

    def send_header(key: str, value: str) -> None:
        resp_headers[key] = value

    def end_headers() -> None:
        pass

    handler.send_response = send_response  # type: ignore[method-assign]
    handler.send_header = send_header  # type: ignore[method-assign]
    handler.end_headers = end_headers  # type: ignore[method-assign]

    if method == "GET":
        handler.do_GET()
    elif method == "POST":
        handler.do_POST()
    elif method == "PUT":
        handler.do_PUT()
    else:
        raise ValueError(f"Unsupported method: {method}")

    return status_box["code"], resp_headers, handler.wfile.getvalue()


class SplitterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        JOBS.clear()
        self.tmp.cleanup()

    def test_text_split_size_and_word_limit(self) -> None:
        in_file = self.root / "sample.txt"
        lines = [f"第{i}行: Google NotebookLM test content line number {i}.\n" for i in range(1, 3001)]
        in_file.write_text("".join(lines), encoding="utf-8")

        out_dir = self.root / "out_txt"
        opts = SplitOptions(max_mb=1.0, max_words=2500, enforce_word_limit=True)
        res = split_file(in_file, out_dir, opts)

        self.assertGreater(len(res.parts), 1)
        self.assertTrue(res.all_under_200mb)
        for p in res.parts:
            self.assertTrue(Path(p.path).exists())
            self.assertLessEqual(p.estimated_words, 2500 + 50)
            self.assertTrue(p.filename.endswith(".txt"))

    def test_csv_header_preserved_and_converted_to_txt(self) -> None:
        in_file = self.root / "sales.csv"
        header = "id,date,region,amount,note\n"
        row = "1001,2026-12-01,Tokyo,50000,NotebookLM upload test row with extra padding text\n"
        content = header + row * 2200
        in_file.write_text(content, encoding="utf-8")

        out_dir = self.root / "out_csv"
        opts = SplitOptions(max_mb=0.08, enforce_word_limit=False, convert_for_notebooklm=True, preserve_csv_header=True)
        res = split_file(in_file, out_dir, opts)

        self.assertGreaterEqual(len(res.parts), 2)
        for p in res.parts:
            self.assertTrue(p.filename.endswith(".txt"))
            self.assertLessEqual(p.size_bytes, int(0.08 * 1024 * 1024))
            first_line = Path(p.path).read_text(encoding="utf-8").splitlines()[0] + "\n"
            self.assertEqual(first_line, header)

    def test_docx_extraction_and_split(self) -> None:
        in_file = self.root / "report.docx"
        doc_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            + "".join(f"<w:p><w:r><w:t>Paragraph {i}: NotebookLM source document.</w:t></w:r></w:p>" for i in range(1, 50))
            + "</w:body></w:document>"
        )
        with zipfile.ZipFile(in_file, "w") as zf:
            zf.writestr("word/document.xml", doc_xml)

        out_dir = self.root / "out_docx"
        res = split_file(in_file, out_dir, SplitOptions(max_mb=1.0, max_words=1000))
        self.assertGreaterEqual(len(res.parts), 1)
        self.assertTrue(res.parts[0].filename.endswith(".md"))
        text = Path(res.parts[0].path).read_text(encoding="utf-8")
        self.assertIn("Paragraph 1: NotebookLM source document.", text)

    def test_epub_extraction_and_split(self) -> None:
        in_file = self.root / "book.epub"
        container = (
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>"
        )
        opf = (
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<manifest><item id="c1" href="chap1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/></spine>'
            "</package>"
        )
        chap1 = "<html><body><h1>Chapter 1</h1><p>Hello NotebookLM from EPUB!</p></body></html>"
        with zipfile.ZipFile(in_file, "w") as zf:
            zf.writestr("META-INF/container.xml", container)
            zf.writestr("OEBPS/content.opf", opf)
            zf.writestr("OEBPS/chap1.xhtml", chap1)

        out_dir = self.root / "out_epub"
        res = split_file(in_file, out_dir, SplitOptions(max_mb=1.0))
        self.assertEqual(len(res.parts), 1)
        text = Path(res.parts[0].path).read_text(encoding="utf-8")
        self.assertIn("# Chapter 1", text)
        self.assertIn("Hello NotebookLM from EPUB!", text)

    def test_pdf_split_with_swift_pdfkit_words_and_size(self) -> None:
        pdf_path = self.root / "multi_text.pdf"
        swift_gen = f"""
import Foundation
import AppKit
import CoreGraphics

var box = CGRect(x: 0, y: 0, width: 612, height: 792)
let url = URL(fileURLWithPath: "{pdf_path}") as CFURL
guard let ctx = CGContext(url, mediaBox: &box, nil) else {{ exit(1) }}
let nsCtx = NSGraphicsContext(cgContext: ctx, flipped: false)
NSGraphicsContext.current = nsCtx

for i in 1...12 {{
    ctx.beginPDFPage(nil)
    let str = "Page \\(i) - NotebookLM PDF Test " + String(repeating: "word ", count: 350)
    (str as NSString).draw(
        in: NSRect(x: 40, y: 40, width: 530, height: 700),
        withAttributes: [.font: NSFont.systemFont(ofSize: 11)]
    )
    ctx.endPDFPage()
}}
ctx.closePDF()
"""
        gen_swift = self.root / "gen_pdf.swift"
        gen_swift.write_text(swift_gen, encoding="utf-8")
        proc = subprocess.run(
            ["swift", "-module-cache-path", "/tmp/swift-module-cache", str(gen_swift)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(pdf_path.exists())

        out_dir = self.root / "out_pdf"
        res = split_file(pdf_path, out_dir, SplitOptions(max_mb=50.0, max_words=1500, enforce_word_limit=True))
        self.assertGreaterEqual(len(res.parts), 2)
        total_pages_seen = 0
        for p in res.parts:
            self.assertTrue(p.filename.endswith(".pdf"))
            self.assertTrue(Path(p.path).exists())
            total_pages_seen += int(p.detail.split("(")[1].split("ページ")[0])
        self.assertEqual(total_pages_seen, 12)

    def test_http_handler_upload_poll_and_zip_download(self) -> None:
        payload = ("NotebookLM HTTP upload test line\n" * 500).encode("utf-8")
        opts_json = json.dumps({
            "max_mb": 10,
            "enforce_word_limit": True,
            "output_parent": str(self.root / "http_out"),
        })
        status, _, body = _invoke_handler(
            "PUT",
            "/api/split-upload",
            body=payload,
            headers={
                "X-Filename": "upload_sample.txt",
                "X-Split-Options": urllib.parse.quote(opts_json),
            },
        )
        self.assertEqual(status, 202, body)
        job_id = json.loads(body.decode("utf-8"))["job_id"]

        job_data = None
        for _ in range(50):
            st, _, jbody = _invoke_handler("GET", f"/api/jobs/{job_id}")
            self.assertEqual(st, 200)
            job_data = json.loads(jbody.decode("utf-8"))
            if job_data["status"] in ("completed", "error"):
                break
            time.sleep(0.05)

        self.assertIsNotNone(job_data)
        self.assertEqual(job_data["status"], "completed", job_data.get("error"))
        self.assertEqual(job_data["result"]["total_parts"], 1)

        st_zip, _, zip_bytes = _invoke_handler("GET", f"/api/download-zip/{job_id}")
        self.assertEqual(st_zip, 200)
        self.assertTrue(zip_bytes.startswith(b"PK"))

    def test_audio_wav_split_with_media_splitter(self) -> None:
        wav_path = self.root / "audio.wav"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 32000)

        out_dir = self.root / "out_audio"
        res = split_file(wav_path, out_dir, SplitOptions(max_mb=10.0))
        self.assertEqual(len(res.parts), 1)
        self.assertTrue(res.parts[0].filename.endswith(".m4a"))
        self.assertTrue(Path(res.parts[0].path).exists())
        self.assertGreater(res.parts[0].size_bytes, 0)


if __name__ == "__main__":
    unittest.main()
