# Ask My Files

**Find any file on your PC by describing what's inside it, fully offline.**

Press **Ctrl+Alt+Space**, type something like

- *the PDF with the rent agreement from last March*
- *photo of the whiteboard with the diagram*
- *screenshot of the flight booking*
- *how much do we spend on groceries*

and Ask My Files lists the matching files, ranked by their **content** and not just their names. Each result shows a thumbnail, the matching text and buttons to open the file or show it in its folder.

Windows search mostly matches file names. Ask My Files reads the text inside PDFs, Word, PowerPoint and Excel files, text files, and even photos, screenshots and scanned PDFs (using the OCR engine built into Windows). It also understands phrases like *last March*, *PDF*, *photo* and *spreadsheet*.

## Private by design

- Everything runs on your PC. No account, no cloud, no telemetry.
- The index is one file in `%LOCALAPPDATA%\ask_my_files` (outside OneDrive, so it never syncs). Deleting that folder removes everything.
- The only download is the small search model (~65 MB, *BAAI/bge-small-en-v1.5*). `setup.bat` fetches it once. After that, the app runs with network access switched off for the model library.

## Install

1. Install [Python 3.10+](https://www.python.org/downloads/) and tick **Add to PATH**.
2. Double-click **`setup.bat`**. It creates a private environment in `%LOCALAPPDATA%\ask_my_files\venv`, installs the packages and downloads the model.
3. Double-click **`start.bat`**. Ask My Files appears in the system tray and starts reading your **Downloads, Documents, Desktop and Pictures** folders in the background, newest files first.

## Use

| Action | How |
|---|---|
| Open the search bar | **Ctrl+Alt+Space** (or click the tray icon) |
| Move through results | ↑ / ↓ |
| Open the file | **Enter**, double-click, or the ↗ button |
| Show it in Explorer | **Ctrl+Enter** or the folder button |
| Close | **Esc**, or click anywhere else |

**Two kinds of results, in one list:**
- **Files by name**: appears instantly as you type, like the Start menu. It covers *every* file in your folders, including zips, videos and installers that have no readable text. Part of a name works (`q3_rev`), words in any order work (`goa video`), and small typos work (`resme` finds *Resume_final.docx*).
- **Matching content**: files whose text matches what you described, even when the name says nothing (*Scan_0012.pdf*).

Tips:
- Describe the **content**: words that are in the file, the topic, the type, roughly when.
- Type words: *PDF, photo/picture/screenshot, Word document, spreadsheet/Excel, slides/presentation*.
- Date words: *today, yesterday, last week, this month, last month, last March, May 2025, 2024, 3 months ago, recent*.
- Search starts working within seconds. **Smart (meaning) search** catches up in the background, so *power bill* also finds *electricity bill*. The tray menu shows the progress.

Right-click the tray icon for **Pause indexing** and **Settings**. In Settings you can choose folders, turn image OCR on or off, change the shortcut, start with Windows, and rebuild the index. If another app already uses Ctrl+Alt+Space, Ask My Files picks a free shortcut and shows it in Settings and in the tray tooltip.

## What it reads

| Type | Files |
|---|---|
| PDF | text PDFs; scanned pages are OCR'd (first 12 pages per file) |
| Documents | .docx, .odt, .rtf |
| Slides | .pptx (including speaker notes) |
| Spreadsheets | .xlsx, .csv |
| Text | .txt, .md, .html, .json, .log, code files, … |
| Images | .jpg, .png, .webp, .bmp, .gif, .tiff (text read by Windows OCR; EXIF date used) |

It skips hidden folders, `node_modules`, `.git`, virtual environments, Office lock files and very large files.

## How it works (for the curious)

```
main.py            tray app entry, single instance, CLI
core/extract.py    text from each file type (PyMuPDF, python-docx, python-pptx, openpyxl)
core/ocr.py        Windows built-in OCR via PowerShell/WinRT, many images per run
core/indexer.py    background thread: scan, watch for changes (watchdog), chunk, store, embed
core/db.py         SQLite: files, text chunks, FTS5 full-text index, float16 vectors
core/embed.py      bge-small embedding model on the CPU via fastembed / ONNX Runtime
core/query.py      understands "PDF", "photo", "last March", "3 months ago", …
core/search.py     hybrid ranking: keywords (BM25 + coverage) + meaning + type/date + filename;
                   NameSearcher: instant file-name matching with typo tolerance
ui/searchbar.py    the floating search bar
ui/settings.py     settings window
ui/hotkey.py       global shortcut (RegisterHotKey)
```

Command line (handy for testing):

```
python main.py index <folder>          index a folder and exit
python main.py search "what you remember"
python main.py stats
python tests/test_search.py            builds sample files in a temp folder and checks 19 content queries, 10 name queries and name-search speed
```

Set the `ASK_MY_FILES_HOME` environment variable to keep a separate, throw-away index (the tests do this).

## Limitations (v1)

- The meaning model is English-first. Other languages still work with exact words.
- A photo with no text in it can only be found by its type, date and file name. There is no visual "what's in the picture" model yet.
- On a big first index, smart search takes a while to catch up: roughly 15–30 text chunks a second on a laptop CPU, capped at 12 chunks per file. Word search is ready almost immediately.
- OCR quality depends on the Windows OCR languages installed (Settings → Time & language → Language).
- Windows only.

## Licence note

Ask My Files uses PyMuPDF, which is AGPL-3.0 licensed, so share the app under a compatible licence (Convert App uses AGPL-3.0 for the same reason).
