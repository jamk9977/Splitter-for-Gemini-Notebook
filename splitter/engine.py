"""Core file splitting engine tailored for Gemini Notebook source limits."""

from __future__ import annotations

import json
import os
import re
import subprocess
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, asdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT_DIR / "bin"
PDF_SPLITTER_BIN = BIN_DIR / "pdf_splitter"
MEDIA_SPLITTER_BIN = BIN_DIR / "media_splitter"

NOTEBOOKLM_HARD_MAX_BYTES = 200 * 1024 * 1024  # 200 MB
NOTEBOOKLM_HARD_MAX_WORDS = 500_000

NATIVE_TEXT_EXTS = {".txt", ".md"}
CONVERTIBLE_TEXT_EXTS = {
    ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".log",
    ".xml", ".html", ".htm", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".rb",
    ".php", ".c", ".cpp", ".h", ".hpp", ".cs", ".swift", ".sql", ".sh",
    ".tex", ".rst", ".srt", ".vtt",
}
MEDIA_EXTS = {
    ".mp3", ".m4a", ".wav", ".aac", ".caf", ".aif", ".aiff",
    ".mp4", ".mov", ".m4v", ".3gp",
}
UNSUPPORTED_MEDIA_EXTS = {".ogg", ".opus", ".flac", ".wma", ".webm", ".mkv", ".avi"}

CJK_RANGES = (
    (0x3040, 0x30FF),  # Hiragana & Katakana
    (0x3400, 0x4DBF),  # CJK Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
)


@dataclass
class SplitOptions:
    max_mb: float = 180.0
    max_words: int = 450_000
    enforce_word_limit: bool = True
    convert_for_notebooklm: bool = True
    preserve_csv_header: bool = True
    add_part_header: bool = True

    @property
    def max_bytes(self) -> int:
        mb = max(0.05, min(199.0, float(self.max_mb)))
        return int(mb * 1024 * 1024)

    @property
    def effective_max_words(self) -> int:
        return max(1_000, int(self.max_words)) if self.enforce_word_limit else 0


@dataclass
class PartResult:
    filename: str
    path: str
    size_bytes: int
    size_mb: float
    detail: str
    estimated_words: int
    under_200mb: bool


@dataclass
class SplitJobResult:
    original_filename: str
    original_size_bytes: int
    original_size_mb: float
    category: str
    output_dir: str
    parts: List[PartResult]
    warnings: List[str]
    all_under_200mb: bool
    exceeds_free_source_limit: bool


def sanitize_base_name(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", stem).strip(" .")
    return cleaned or "source"


def estimate_notebooklm_words(text: str) -> int:
    """Estimate word count conservatively for both space-separated and CJK text."""
    if not text:
        return 0
    ws_words = len(text.split())
    cjk_chars = sum(
        1 for ch in text
        if any(lo <= ord(ch) <= hi for lo, hi in CJK_RANGES)
    )
    return max(ws_words, cjk_chars // 2 + ws_words // 2)


def detect_text_encoding(file_path: Path) -> str:
    with file_path.open("rb") as f:
        sample = f.read(256 * 1024)
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for enc in ("utf-8", "cp932", "euc_jp", "utf-16", "latin-1"):
        try:
            sample.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "utf-8"


def _iter_wrapped_utf8_chunks(line: str, max_bytes: int, max_words: int) -> Iterable[str]:
    """Split an abnormally long single line into valid UTF-8 chunks within limits."""
    buf: List[str] = []
    cur_bytes = 0
    cur_words = 0
    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        ch_is_cjk = any(lo <= ord(ch) <= hi for lo, hi in CJK_RANGES)
        ch_words = 1 if (ch_is_cjk or ch.isspace()) else 0
        if buf and (
            cur_bytes + ch_bytes > max_bytes
            or (max_words > 0 and cur_words + ch_words > max_words)
        ):
            yield "".join(buf)
            buf = [ch]
            cur_bytes = ch_bytes
            cur_words = ch_words
        else:
            buf.append(ch)
            cur_bytes += ch_bytes
            cur_words += ch_words
    if buf:
        yield "".join(buf)


def split_line_stream(
    lines: Iterable[str],
    output_dir: Path,
    base_name: str,
    out_ext: str,
    options: SplitOptions,
    original_filename: str,
    header_line: Optional[str] = None,
    include_part_banner: bool = True,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    total_bytes_hint: int = 0,
) -> tuple[List[PartResult], List[str]]:
    """Stream lines into size- and word-bounded UTF-8 text/markdown source files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = options.max_bytes
    max_words = options.effective_max_words

    parts: List[PartResult] = []
    warnings: List[str] = []

    part_idx = 1
    line_start = 1
    current_line_num = 0
    bytes_read_estimate = 0

    current_file = None
    current_path: Optional[Path] = None
    current_bytes = 0
    current_words = 0
    part_line_count = 0

    def open_new_part() -> None:
        nonlocal current_file, current_path, current_bytes, current_words, part_line_count, line_start
        part_name = f"{base_name}_part{part_idx:03d}{out_ext}"
        current_path = output_dir / part_name
        current_file = current_path.open("w", encoding="utf-8", newline="")
        current_bytes = 0
        current_words = 0
        part_line_count = 0
        line_start = current_line_num + 1

        if include_part_banner and options.add_part_header:
            banner = f"<!-- Source: {original_filename} | Part {part_idx} -->\n\n" if out_ext == ".md" else f"[Source: {original_filename} | Part {part_idx}]\n\n"
            banner_bytes = len(banner.encode("utf-8"))
            if banner_bytes < max_bytes:
                current_file.write(banner)
                current_bytes += banner_bytes
                current_words += estimate_notebooklm_words(banner)

        if header_line:
            hdr_bytes = len(header_line.encode("utf-8"))
            if current_bytes + hdr_bytes < max_bytes:
                current_file.write(header_line)
                current_bytes += hdr_bytes
                current_words += estimate_notebooklm_words(header_line)

    def close_current_part() -> None:
        nonlocal current_file, current_path, part_idx
        if current_file is None or current_path is None:
            return
        current_file.close()
        size_b = current_path.stat().st_size
        end_line = line_start + max(0, part_line_count - 1)
        parts.append(PartResult(
            filename=current_path.name,
            path=str(current_path),
            size_bytes=size_b,
            size_mb=round(size_b / (1024 * 1024), 2),
            detail=f"{line_start:,}〜{end_line:,} 行目",
            estimated_words=current_words,
            under_200mb=size_b <= NOTEBOOKLM_HARD_MAX_BYTES,
        ))
        current_file = None
        current_path = None
        part_idx += 1

    open_new_part()

    for raw_line in lines:
        current_line_num += 1
        line_bytes = len(raw_line.encode("utf-8"))
        bytes_read_estimate += line_bytes
        line_words = estimate_notebooklm_words(raw_line)

        if progress_cb and total_bytes_hint > 0 and current_line_num % 5000 == 0:
            pct = min(0.95, bytes_read_estimate / total_bytes_hint)
            progress_cb(pct, f"テキスト分割中... ({part_idx} ファイル目)")

        # Handle single line larger than budget
        overhead = len((header_line or "").encode("utf-8")) + 256
        effective_budget = max(1024, max_bytes - overhead)
        if line_bytes > effective_budget or (max_words > 0 and line_words > max_words):
            if part_line_count > 0:
                close_current_part()
                open_new_part()
            for chunk in _iter_wrapped_utf8_chunks(raw_line, effective_budget, max_words or 0):
                chunk_b = len(chunk.encode("utf-8"))
                chunk_w = estimate_notebooklm_words(chunk)
                if part_line_count > 0 and (
                    current_bytes + chunk_b > max_bytes
                    or (max_words > 0 and current_words + chunk_w > max_words)
                ):
                    close_current_part()
                    open_new_part()
                current_file.write(chunk)
                current_bytes += chunk_b
                current_words += chunk_w
                part_line_count += 1
            continue

        would_exceed_bytes = (current_bytes + line_bytes) > max_bytes
        would_exceed_words = (max_words > 0) and ((current_words + line_words) > max_words)

        if part_line_count > 0 and (would_exceed_bytes or would_exceed_words):
            close_current_part()
            open_new_part()

        current_file.write(raw_line)
        current_bytes += line_bytes
        current_words += line_words
        part_line_count += 1

    if part_line_count > 0 or not parts:
        close_current_part()
    else:
        if current_file:
            current_file.close()
        if current_path and current_path.exists():
            current_path.unlink()

    return parts, warnings


class _SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        t = tag.lower()
        if t in {"script", "style"}:
            self._skip_depth += 1
        elif t in {"h1", "h2", "h3", "h4"}:
            level = int(t[1])
            self._chunks.append("\n" + "#" * level + " ")
        elif t in {"p", "div", "li", "tr", "br", "section", "article"}:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in {"h1", "h2", "h3", "h4", "p"}:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [line.strip() for line in raw.splitlines()]
        cleaned: List[str] = []
        blank_run = 0
        for line in lines:
            if not line:
                blank_run += 1
                if blank_run <= 1:
                    cleaned.append("")
            else:
                blank_run = 0
                cleaned.append(line)
        return "\n".join(cleaned).strip() + "\n"


def _iter_docx_lines(file_path: Path) -> Iterable[str]:
    with zipfile.ZipFile(file_path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("DOCX内に word/document.xml が見つかりません。")
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for para in root.iter(f"{ns_w}p"):
        texts = [node.text for node in para.iter(f"{ns_w}t") if node.text]
        line = "".join(texts).strip()
        if line:
            yield line + "\n\n"


def _iter_epub_lines(file_path: Path) -> Iterable[str]:
    with zipfile.ZipFile(file_path, "r") as zf:
        names = zf.namelist()
        opf_path = None
        if "META-INF/container.xml" in names:
            c_root = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in c_root.iter():
                if elem.tag.endswith("rootfile") and "full-path" in elem.attrib:
                    opf_path = elem.attrib["full-path"]
                    break

        ordered_items: List[str] = []
        if opf_path and opf_path in names:
            opf_dir = str(Path(opf_path).parent)
            opf_root = ET.fromstring(zf.read(opf_path))
            manifest = {}
            for item in opf_root.iter():
                if item.tag.endswith("item") and "id" in item.attrib and "href" in item.attrib:
                    manifest[item.attrib["id"]] = item.attrib["href"]
            for itemref in opf_root.iter():
                if itemref.tag.endswith("itemref") and "idref" in itemref.attrib:
                    href = manifest.get(itemref.attrib["idref"])
                    if href:
                        href = urllib.parse.unquote(href)
                        full = href if opf_dir in ("", ".") else f"{opf_dir}/{href}"
                        if full in names:
                            ordered_items.append(full)

        if not ordered_items:
            ordered_items = sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))

        if not ordered_items:
            raise ValueError("EPUB内にテキストコンテンツが見つかりませんでした。")

        for item_name in ordered_items:
            raw_html = zf.read(item_name).decode("utf-8", errors="replace")
            parser = _SimpleHTMLTextExtractor()
            parser.feed(raw_html)
            text = parser.get_text()
            if text.strip():
                for line in text.splitlines(keepends=True):
                    yield line
                yield "\n"


def _split_pdf(
    input_path: Path,
    output_dir: Path,
    base_name: str,
    options: SplitOptions,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> tuple[List[PartResult], List[str]]:
    if not PDF_SPLITTER_BIN.exists():
        raise FileNotFoundError(f"PDF分割ツールが見つかりません: {PDF_SPLITTER_BIN}")

    if progress_cb:
        progress_cb(0.15, "PDFを解析してページ単位で分割中...")

    cmd = [
        str(PDF_SPLITTER_BIN),
        "split",
        str(input_path),
        str(output_dir),
        base_name,
        str(options.max_bytes),
        str(options.effective_max_words),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or "PDF分割に失敗しました。"
        raise RuntimeError(err)

    data = json.loads(proc.stdout)
    parts: List[PartResult] = []
    for item in data.get("parts", []):
        size_b = int(item["sizeBytes"])
        parts.append(PartResult(
            filename=item["filename"],
            path=item["path"],
            size_bytes=size_b,
            size_mb=round(size_b / (1024 * 1024), 2),
            detail=f"p.{item['startPage']}〜{item['endPage']} ({item['pageCount']}ページ)",
            estimated_words=int(item.get("estimatedWords", 0)),
            under_200mb=size_b <= NOTEBOOKLM_HARD_MAX_BYTES,
        ))
    return parts, list(data.get("warnings", []))


def _split_media(
    input_path: Path,
    output_dir: Path,
    base_name: str,
    options: SplitOptions,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> tuple[List[PartResult], List[str]]:
    if not MEDIA_SPLITTER_BIN.exists():
        raise FileNotFoundError(f"音声・動画分割ツールが見つかりません: {MEDIA_SPLITTER_BIN}")

    if progress_cb:
        progress_cb(0.15, "音声トラックを抽出・M4A分割中...")

    cmd = [
        str(MEDIA_SPLITTER_BIN),
        "split",
        str(input_path),
        str(output_dir),
        base_name,
        str(options.max_bytes),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or "音声/動画の分割に失敗しました。"
        raise RuntimeError(err)

    data = json.loads(proc.stdout)
    parts: List[PartResult] = []
    for item in data.get("parts", []):
        size_b = int(item["sizeBytes"])
        s = float(item["startSeconds"])
        e = float(item["endSeconds"])
        parts.append(PartResult(
            filename=item["filename"],
            path=item["path"],
            size_bytes=size_b,
            size_mb=round(size_b / (1024 * 1024), 2),
            detail=f"{_fmt_hms(s)} 〜 {_fmt_hms(e)}",
            estimated_words=0,
            under_200mb=size_b <= NOTEBOOKLM_HARD_MAX_BYTES,
        ))
    return parts, list(data.get("warnings", []))


def _fmt_hms(seconds: float) -> str:
    sec = int(max(0, seconds))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def split_file(
    input_path: Path,
    output_dir: Path,
    options: Optional[SplitOptions] = None,
    original_filename: Optional[str] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> SplitJobResult:
    """Split a file into Gemini Notebook-ready source files under 200MB."""
    opts = options or SplitOptions()
    input_path = Path(input_path)
    output_dir = Path(output_dir)
    if not input_path.exists():
        raise FileNotFoundError(f"ファイルが見つかりません: {input_path}")

    orig_name = unicodedata.normalize("NFC", original_filename or input_path.name)
    ext = Path(orig_name).suffix.lower()
    base_name = sanitize_base_name(orig_name)
    orig_size = input_path.stat().st_size

    warnings: List[str] = []
    category = "unknown"

    if ext == ".pdf":
        category = "PDFドキュメント"
        parts, w = _split_pdf(input_path, output_dir, base_name, opts, progress_cb)
        warnings.extend(w)

    elif ext in NATIVE_TEXT_EXTS or ext in CONVERTIBLE_TEXT_EXTS:
        category = "テキスト / データ"
        encoding = detect_text_encoding(input_path)
        is_tabular = ext in {".csv", ".tsv"}
        out_ext = ext if (ext in NATIVE_TEXT_EXTS or not opts.convert_for_notebooklm) else ".txt"
        if ext in CONVERTIBLE_TEXT_EXTS and opts.convert_for_notebooklm:
            warnings.append(f"Gemini Notebookが直接読み込めるよう拡張子を {ext} → {out_ext} に変換して分割しました。")

        with input_path.open("r", encoding=encoding, errors="replace") as f:
            first_line = None
            if is_tabular and opts.preserve_csv_header:
                first_line = f.readline()

            def _line_gen() -> Iterable[str]:
                for line in f:
                    yield line

            parts, w = split_line_stream(
                lines=_line_gen(),
                output_dir=output_dir,
                base_name=base_name,
                out_ext=out_ext,
                options=opts,
                original_filename=orig_name,
                header_line=first_line,
                include_part_banner=not is_tabular,
                progress_cb=progress_cb,
                total_bytes_hint=orig_size,
            )
            warnings.extend(w)

    elif ext == ".docx":
        category = "Wordドキュメント (.docx → .md)"
        warnings.append("大容量のDOCXを分割するため、テキスト構造をMarkdown (.md) ソースとして抽出・分割しました。")
        parts, w = split_line_stream(
            lines=_iter_docx_lines(input_path),
            output_dir=output_dir,
            base_name=base_name,
            out_ext=".md",
            options=opts,
            original_filename=orig_name,
            include_part_banner=True,
            progress_cb=progress_cb,
            total_bytes_hint=orig_size,
        )
        warnings.extend(w)

    elif ext == ".epub":
        category = "電子書籍 (.epub → .md)"
        warnings.append("EPUBの本文を章順にMarkdown (.md) ソースとして抽出・分割しました。")
        parts, w = split_line_stream(
            lines=_iter_epub_lines(input_path),
            output_dir=output_dir,
            base_name=base_name,
            out_ext=".md",
            options=opts,
            original_filename=orig_name,
            include_part_banner=True,
            progress_cb=progress_cb,
            total_bytes_hint=orig_size,
        )
        warnings.extend(w)

    elif ext in MEDIA_EXTS:
        category = "音声 / 動画 (→ .m4a)"
        if ext in {".mp4", ".mov", ".m4v", ".3gp"}:
            warnings.append("動画ファイルから音声トラックを抽出し、Gemini Notebook対応の .m4a 音声ソースに分割しました。")
        parts, w = _split_media(input_path, output_dir, base_name, opts, progress_cb)
        warnings.extend(w)

    elif ext in UNSUPPORTED_MEDIA_EXTS:
        raise ValueError(
            f"{ext} 形式はmacOS標準の音声エンジンで直接読み込めません。"
            "先に .mp3 / .m4a / .mp4 形式に変換するか、ffmpeg等を導入してください。"
        )
    else:
        raise ValueError(
            f"非対応のファイル形式です ({ext or '拡張子なし'})。"
            "PDF、TXT、MD、CSV、JSON、LOG、DOCX、EPUB、MP3、WAV、M4A、MP4、MOV などに対応しています。"
        )

    if len(parts) > 50:
        warnings.append(
            f"分割数が {len(parts)} 個になりました。Gemini Notebook無料プランの上限は1ノートブックあたり50ソースです（Plus/Proは最大600ソース）。複数ノートブックに分けてアップロードすることをおすすめします。"
        )

    all_under = all(p.under_200mb for p in parts)
    if progress_cb:
        progress_cb(1.0, "完了")

    return SplitJobResult(
        original_filename=orig_name,
        original_size_bytes=orig_size,
        original_size_mb=round(orig_size / (1024 * 1024), 2),
        category=category,
        output_dir=str(output_dir),
        parts=parts,
        warnings=warnings,
        all_under_200mb=all_under,
        exceeds_free_source_limit=len(parts) > 50,
    )


def result_to_dict(result: SplitJobResult) -> dict:
    d = asdict(result)
    d["total_parts"] = len(result.parts)
    return d
