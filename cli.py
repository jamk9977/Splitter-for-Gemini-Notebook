#!/usr/bin/env python3
"""CLI entrypoint for Splitter for Gemini Notebook."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from splitter.engine import SplitOptions, split_file


def main() -> int:
    parser = argparse.ArgumentParser(
        description="200MBを超えるファイルをGemini Notebook用のソースファイル群に分割します。"
    )
    parser.add_argument("input_file", help="分割したいファイルのパス")
    parser.add_argument("-o", "--output-dir", help="出力先ディレクトリ (省略時は元ファイルと同じ場所に作成)")
    parser.add_argument("--max-mb", type=float, default=180.0, help="1ファイルあたりの上限サイズ MB (既定: 180)")
    parser.add_argument("--max-words", type=int, default=450000, help="1ファイルあたりの推定上限語数 (既定: 450000)")
    parser.add_argument("--no-word-limit", action="store_true", help="単語数上限チェックを無効化")
    parser.add_argument("--keep-ext", action="store_true", help="非対応拡張子を.txtへ変換せず維持")
    parser.add_argument("--no-csv-header", action="store_true", help="CSV/TSVの先頭行コピーを無効化")
    parser.add_argument("--no-part-header", action="store_true", help="Part番号メモの追記を無効化")

    args = parser.parse_args()
    in_path = Path(args.input_file).expanduser().resolve()
    if not in_path.is_file():
        print(f"エラー: ファイルが見つかりません: {in_path}", file=sys.stderr)
        return 1

    out_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else in_path.parent / f"{in_path.stem}_notebooklm_sources"
    )

    opts = SplitOptions(
        max_mb=args.max_mb,
        max_words=args.max_words,
        enforce_word_limit=not args.no_word_limit,
        convert_for_notebooklm=not args.keep_ext,
        preserve_csv_header=not args.no_csv_header,
        add_part_header=not args.no_part_header,
    )

    res = split_file(in_path, out_dir, opts)
    print(f"元ファイル: {res.original_filename} ({res.original_size_mb} MB)")
    print(f"出力先:     {res.output_dir}")
    print(f"生成数:     {len(res.parts)} ファイル")
    for w in res.warnings:
        print(f"  [注意] {w}")
    for i, p in enumerate(res.parts, 1):
        print(f"  {i:02d}. {p.filename} | {p.size_mb} MB | {p.detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
