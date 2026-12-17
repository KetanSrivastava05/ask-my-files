"""Ask My Files - find any file on your PC by describing what's in it. Fully offline.

Run:   start.bat                       (tray app; press Ctrl+Alt+Space to search)
CLI:   python main.py index <folder>   (index a folder into the current index and exit)
       python main.py search "<what you remember>"
       python main.py stats
Set ASK_MY_FILES_HOME to use a separate index (the tests do this).
"""
import os
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# pythonw has no console: give libraries that print somewhere harmless to write.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))


def cli(argv) -> int:
    import time
    from core.config import db_path
    from core.db import Index
    index = Index(db_path())
    cmd = argv[0]
    if cmd == "index":
        from core.indexer import Indexer
        t = time.time()
        ix = Indexer(index, [str(Path(a).resolve()) for a in argv[1:]],
                     on_progress=lambda st: print(f"  {st['phase']}: {st.get('current', '')}", flush=True))
        ix.run_once()
        print(f"Indexed in {time.time() - t:.1f}s: {index.stats()}")
    elif cmd == "search":
        import datetime as dt
        from core.search import Searcher
        t = time.time()
        from core.search import NameSearcher
        for h in NameSearcher(index).search(" ".join(argv[1:])):
            print(f"  [name] {h.score:5.3f}  {h.name}  ({', '.join(h.why)})")
        q, hits = Searcher(index).search(" ".join(argv[1:]))
        print(f"query: text={q.text!r} keywords={q.keywords} kinds={sorted(q.kinds)} "
              f"dates={q.start and q.start.date()}..{q.end and q.end.date()}  ({(time.time() - t) * 1000:.0f} ms)")
        for h in hits[:10]:
            when = dt.datetime.fromtimestamp(h.date).strftime("%Y-%m-%d") if h.date else "?"
            print(f"{h.score:6.3f}  {h.name}  [{h.kind}, {when}]  {', '.join(h.why)}")
            print(f"        {h.snippet[:150]}")
    elif cmd == "stats":
        print(index.stats())
    else:
        print(__doc__)
        return 2
    return 0


def screenshot(query: str, out: str) -> int:
    """Developer check: render the search bar for a query into a PNG (no hotkey, no tray)."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from core.config import db_path
    from core.db import Index
    from core.search import NameSearcher, Searcher
    from ui.searchbar import SearchBar
    app = QApplication(sys.argv)
    index = Index(db_path())
    bar = SearchBar(Searcher(index).search, NameSearcher(index).search)
    bar.set_status("12 files indexed")
    bar.popup()
    bar.edit.setText(query)
    QTimer.singleShot(6000, lambda: (bar.grab().save(out), app.quit()))
    return app.exec()


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "screenshot":
        return screenshot(sys.argv[2], sys.argv[3])
    if len(sys.argv) >= 2 and sys.argv[1] in ("index", "search", "stats"):
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        return cli(sys.argv[1:])

    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Ask My Files")
    app.setStyle("Fusion")          # our windows are light-themed; don't inherit dark-mode text colours
    from PySide6.QtGui import QPalette, QColor
    pal = app.palette()
    for role, c in ((QPalette.Window, "#fbfbfc"), (QPalette.WindowText, "#1f1f24"), (QPalette.Base, "#ffffff"),
                    (QPalette.Text, "#1f1f24"), (QPalette.Button, "#f1f1f4"), (QPalette.ButtonText, "#1f1f24"),
                    (QPalette.Highlight, "#0a66e6"), (QPalette.HighlightedText, "#ffffff"),
                    (QPalette.ToolTipBase, "#ffffff"), (QPalette.ToolTipText, "#1f1f24")):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)

    # Single instance: a second launch just asks the running one to show the search bar.
    sock = QLocalSocket()
    sock.connectToServer("ask_my_files_instance")
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer("ask_my_files_instance")
    server = QLocalServer()
    server.listen("ask_my_files_instance")

    from ui.app import Controller, app_icon
    app.setWindowIcon(app_icon())
    controller = Controller(app, server)  # noqa: F841  (kept alive)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main() or 0)
