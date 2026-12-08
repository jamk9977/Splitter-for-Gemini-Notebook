#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
echo "Splitter for Gemini Notebook を起動しています..."
echo "終了するにはこのウィンドウで Ctrl+C を押してください。"
python3 app.py
