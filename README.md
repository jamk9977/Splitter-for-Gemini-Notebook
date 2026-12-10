<p align="center"><img src="assets/AppIcon.png" width="128" alt="app icon"></p>

# Splitter for Gemini Notebook

*（旧 NotebookLM 用 / formerly NotebookLM）*

**[日本語](#日本語) | [English](#english)**

<p align="center">
  <img src="docs/screenshot.png" width="720" alt="Splitter for Gemini Notebook: several files queued for splitting">
  <br><br>
  <img src="docs/screenshot-results.png" width="720" alt="Splitter for Gemini Notebook: results for each file">
</p>

---

## 日本語

200MB を超える、または 50 万語を超えるファイルを、**Gemini Notebook（旧 NotebookLM）** にそのままアップロードできるソースファイル群（各 200MB 以下・50 万語以下）へ自動で分割・変換する、Mac 用のローカルアプリです。

> **200MB 未満でも要注意**: 文字の多い PDF などは、数十 MB でも 50 万語を超えて Gemini Notebook に追加できないことがあります。そのようなファイルもこのアプリで分割できます。

### 主な特徴
- **独立した Mac アプリ**: ターミナルやブラウザを開かず、専用ウィンドウで操作できます（日本語 / 英語 UI 切り替え対応）。Apple Silicon・Intel 両対応。
- **完全ローカル処理**: ファイルを外部サーバーへ一切送信しません。アプリ内部の通信は自分の Mac の中（`127.0.0.1`）だけで完結します。
- **200MB 上限 & 50 万語上限の両対応**: 既定値は 180MB・45 万語。余裕を持って分割し、取り込み失敗を防ぎます。
- **形式ごとのスマート分割**:

| 形式 | 処理内容 |
|---|---|
| PDF (`.pdf`) | macOS 標準 PDFKit でページ単位に分割。画像の多い重いページでも実測サイズで 200MB 以下に調整 |
| テキスト・データ (`.txt` `.md` `.csv` `.tsv` `.json` `.log` ほか) | 行単位で UTF-8 出力。CSV/TSV は各パートに見出し行を自動付与。非対応拡張子は `.txt` に変換 |
| Word / 電子書籍 (`.docx` `.epub`) | 本文を抽出し Markdown (`.md`) として分割 |
| 音声・動画 (`.mp3` `.m4a` `.wav` `.mp4` `.mov` ほか) | macOS 標準 AVFoundation で音声を抽出し、`.m4a` に分割 |

### 動作環境
- macOS 12 (Monterey) 以降
- Python 3（macOS の `/usr/bin/python3`。未導入の場合、初回起動時に Command Line Tools のインストールを案内されます）

### インストール
1. [Releases](../../releases) から `Splitter-for-Gemini-Notebook-x.y.z-macOS.zip` をダウンロードして展開します。
2. `Splitter for Gemini Notebook.app` を「アプリケーション」フォルダへ移動します。
3. **初回のみ**: このアプリは Apple の署名を受けていないため、ダブルクリックでは「開発元を確認できません」と表示されます。
   - アプリを **右クリック（Control + クリック）→「開く」→「開く」** を選んでください。
   - macOS 15 以降で上記が出ない場合は、一度開こうとしたあと **システム設定 → プライバシーとセキュリティ → 「このまま開く」** を選んでください。

### 使い方
- アプリを起動し、ファイルをウィンドウへドラッグ＆ドロップ（または `.app` アイコンへドロップ）。**複数ファイルをまとめて投入でき**、「分割を実行する」で一覧の順に 1 つずつ処理します。
- 出力先フォルダを選ばなかった場合は、デスクトップにファイルごとに「ファイル名_日時」の新規フォルダを作って保存します。ZIP でまとめてダウンロードすることもできます。

#### コマンドライン（CLI）
```bash
python3 cli.py /path/to/large_file.pdf --max-mb 180
python3 cli.py a.pdf b.epub c.mp4 -o ~/Desktop/out   # 複数ファイル
python3 cli.py --help   # すべてのオプション
```

#### ブラウザ版 GUI
```bash
python3 app.py
```

### ソースからビルド
Xcode Command Line Tools（`swiftc`）が必要です。
```bash
./build.sh      # Splitter for Gemini Notebook.app を作成
./release.sh    # 配布用 ZIP を dist/ に作成
python3 -m unittest discover -s tests   # テスト
```

### 注意
- 本ツールは個人開発の非公式ツールであり、Google とは関係ありません。「Gemini Notebook」「NotebookLM」は Google LLC の商標です。上限値は変更される可能性があります。
- 不具合報告・要望は [Issues](../../issues) へどうぞ。

### ライセンス
Copyright (C) 2026 jamk9977

[GNU General Public License v3.0](LICENSE) で公開しています。自由に使用・改変・再配布できますが、改変版を配布する場合はそのソースコードも GPLv3 で公開する必要があります。

ただし **アプリアイコン（`assets/` 内のファイル）は GPL の対象外で、無断使用を禁止します**。改変版を配布する場合はアイコンを独自のものに差し替えてください。詳しくは [assets/LICENSE](assets/LICENSE) をご覧ください。

---

## English

A local macOS app that automatically splits files over 200 MB or 500,000 words into source files that **Gemini Notebook (formerly NotebookLM)** accepts — each under 200 MB and 500,000 words.

> **Small files can hit the limit too**: a text-heavy PDF of only a few dozen MB can exceed 500,000 words and be rejected by Gemini Notebook. This app splits those as well.

### Features
- **Standalone Mac app**: no terminal or browser needed. Japanese / English UI. Runs natively on Apple Silicon and Intel.
- **100% local**: your files are never uploaded anywhere. The app only talks to itself on `127.0.0.1`.
- **Respects both limits**: defaults to 180 MB and 450,000 words per part, leaving headroom so imports don't fail.
- **Format-aware splitting**:

| Format | How it is split |
|---|---|
| PDF (`.pdf`) | Page-based split with macOS PDFKit; measures actual output size, so image-heavy pages still stay under 200 MB |
| Text & data (`.txt` `.md` `.csv` `.tsv` `.json` `.log`, …) | Line-based UTF-8 output. CSV/TSV header row is repeated in every part. Unsupported extensions are converted to `.txt` |
| Word / e-books (`.docx` `.epub`) | Text is extracted and split as Markdown (`.md`) |
| Audio & video (`.mp3` `.m4a` `.wav` `.mp4` `.mov`, …) | Audio is extracted with AVFoundation and split into `.m4a` files |

### Requirements
- macOS 12 (Monterey) or later
- Python 3 (`/usr/bin/python3`; if missing, macOS offers to install the Command Line Tools)

### Install
1. Download `Splitter-for-Gemini-Notebook-x.y.z-macOS.zip` from [Releases](../../releases) and unzip it.
2. Move `Splitter for Gemini Notebook.app` to your Applications folder.
3. **First launch only**: the app is not notarized by Apple, so macOS will say the developer cannot be verified.
   - **Right-click (Control-click) the app → Open → Open.**
   - On macOS 15 or later, if that option doesn't appear, try opening it once, then go to **System Settings → Privacy & Security → Open Anyway**.

### Usage
- Launch the app and drop files onto the window (or onto the app icon). **You can add several files at once**; "Start Splitting" processes them one by one in list order.
- If no output folder is chosen, each file's parts are saved in its own new "filename_datetime" folder on the Desktop. You can also download them as a ZIP.

#### Command line
```bash
python3 cli.py /path/to/large_file.pdf --max-mb 180
python3 cli.py a.pdf b.epub c.mp4 -o ~/Desktop/out   # multiple files
python3 cli.py --help
```

#### Browser GUI
```bash
python3 app.py
```

### Build from source
Requires Xcode Command Line Tools (`swiftc`).
```bash
./build.sh      # builds Splitter for Gemini Notebook.app
./release.sh    # creates a release ZIP in dist/
python3 -m unittest discover -s tests
```

### Disclaimer
This is an unofficial personal project and is not affiliated with Google. "Gemini Notebook" and "NotebookLM" are trademarks of Google LLC. Limits may change.
Bug reports and feature requests are welcome in [Issues](../../issues).

### License
Copyright (C) 2026 jamk9977

Licensed under the [GNU General Public License v3.0](LICENSE). You may use, modify and redistribute it, but any distributed modified version must also be released under GPLv3 with its source code.

**The app icon (files in `assets/`) is not covered by the GPL and is All Rights Reserved.** Forks must use their own icon. See [assets/LICENSE](assets/LICENSE).
