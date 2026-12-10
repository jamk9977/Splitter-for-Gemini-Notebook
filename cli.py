#!/usr/bin/env python3
"""CLI entrypoint for Splitter for Gemini Notebook."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from splitter.engine import SplitOptions, split_file


def main() -> int:
    parser = argparse.ArgumentParser(
        description="200MBまたは50万語を超えるファイルをGemini Notebook用のソースファイル群に分割します。"
    )
    parser.add_argument("input_files", nargs="+", metavar="input_file", help="分割したいファイルのパス (複数指定可)")
    parser.add_argument(
        "-o", "--output-dir",
        help="出力先ディレクトリ (省略時は元ファイルと同じ場所に作成。複数ファイル時はこの中にファイルごとのフォルダを作成)",
    )
    parser.add_argument("--max-mb", type=float, default=180.0, help="1ファイルあたりの上限サイズ MB (既定: 180)")
    parser.add_argument("--max-words", type=int, default=450000, help="1ファイルあたりの推定上限語数 (既定: 450000)")
    parser.add_argument("--no-word-limit", action="store_true", help="単語数上限チェックを無効化")
    parser.add_argument("--keep-ext", action="store_true", help="非対応拡張子を.txtへ変換せず維持")
    parser.add_argument("--no-csv-header", action="store_true", help="CSV/TSVの先頭行コピーを無効化")
    parser.add_argument("--no-part-header", action="store_true", help="Part番号メモの追記を無効化")

    args = parser.parse_args()
    opts = SplitOptions(
        max_mb=args.max_mb,
        max_words=args.max_words,
        enforce_word_limit=not args.no_word_limit,
        convert_for_notebooklm=not args.keep_ext,
        preserve_csv_header=not args.no_csv_header,
        add_part_header=not args.no_part_header,
    )

    multiple = len(args.input_files) > 1
    failures = 0
    used_dirs = set()
    for idx, raw in enumerate(args.input_files, 1):
        in_path = Path(raw).expanduser().resolve()
        if multiple:
            print(f"\n[{idx}/{len(args.input_files)}] {in_path.name}")
        if not in_path.is_file():
            print(f"エラー: ファイルが見つかりません: {in_path}", file=sys.stderr)
            failures += 1
            continue

        default_name = f"{in_path.stem}_notebooklm_sources"
        if args.output_dir:
            out_dir = Path(args.output_dir).expanduser().resolve()
            if multiple:
                out_dir = out_dir / default_name
        else:
            out_dir = in_path.parent / default_name
        # Two inputs with the same name must not write into the same folder.
        base_dir, n = out_dir, 2
        while out_dir in used_dirs:
            out_dir = base_dir.with_name(f"{base_dir.name}_{n}")
            n += 1
        used_dirs.add(out_dir)

        try:
            res = split_file(in_path, out_dir, opts)
        except Exception as exc:
            print(f"エラー: {in_path.name}: {exc}", file=sys.stderr)
            failures += 1
            continue

        print(f"元ファイル: {res.original_filename} ({res.original_size_mb} MB)")
        print(f"出力先:     {res.output_dir}")
        print(f"生成数:     {len(res.parts)} ファイル")
        for w in res.warnings:
            print(f"  [注意] {w}")
        for i, p in enumerate(res.parts, 1):
            print(f"  {i:02d}. {p.filename} | {p.size_mb} MB | {p.detail}")

    if multiple:
        print(f"\n完了: {len(args.input_files) - failures} 件成功 / {failures} 件失敗")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())
