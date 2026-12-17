"""End-to-end check: build sample files, index them into a throw-away index, run natural queries.

    python tests/test_search.py            (uses a temp folder, deletes it afterwards)
Exit code 0 = every query found the right file first.
"""
import datetime as dt
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

NOW = dt.datetime(2026, 12, 16, 12, 0)

CASES = [
    ("the PDF with the rent agreement from last March", "Scan_0012.pdf"),
    ("photo of the whiteboard with the diagram", "IMG_20260412_101500.jpg"),
    ("lease contract", "Scan_0012.pdf"),
    ("how much is the security deposit for the flat", "Scan_0012.pdf"),
    ("flight booking screenshot", "Screenshot 2026-11-02 143000.png"),
    ("ticket to mumbai", "Screenshot 2026-11-02 143000.png"),
    ("banana bread recipe", "notes.txt"),
    ("how much do we spend on groceries", "budget.xlsx"),
    ("blood test results", "report_8841.pdf"),
    ("lab report hemoglobin", "report_8841.pdf"),
    ("sales presentation", "Q3_review.pptx"),
    ("my CV", "Resume_final.docx"),
    ("electricity bill from march", "invoice_2026_03.pdf"),
    ("power bill", "invoice_2026_03.pdf"),
    ("holiday plans goa", "trip_plan.md"),
    ("software licence terms", "agreement_template.docx"),
    ("spreadsheet", "budget.xlsx"),
    ("photos from april", "IMG_20260412_101500.jpg"),
    ("system design sketch", "IMG_20260412_101500.jpg"),
]


# File-name search: (what you type, file that must be the first name match; None = no name matches)
NAME_CASES = [
    ("phoenix", "Project Phoenix Budget FINAL.zip"),        # a file with no readable text
    ("goa video", "goa_trip_video.mp4"),                     # words in any order, other file type
    ("Q3_rev", "Q3_review.pptx"),                            # partial, typed as in the name
    ("resume", "Resume_final.docx"),
    ("resme", "Resume_final.docx"),                          # typo
    ("invocie", "invoice_2026_03.pdf"),                      # swapped letters
    ("IMG_0001", "IMG_0001.jpg"),                            # photo without text
    ("screenshot 2026-11", "Screenshot 2026-11-02 143000.png"),
    ("budget", "budget.xlsx"),                               # exact name beats 'Project Phoenix Budget…'
    ("the PDF with the rent agreement from last March", None),  # sentences don't produce noise
]


def name_tests(index) -> int:
    from core.search import NameSearcher
    ns = NameSearcher(index)
    fails = 0
    for query, want in NAME_CASES:
        t = time.time()
        hits = ns.search(query)
        ms = (time.time() - t) * 1000
        got = hits[0].name if hits else None
        ok = got == want
        fails += not ok
        print(f"{'PASS' if ok else 'FAIL'}  name {query!r:50} -> {got or '(no name match)'}"
              f"{'' if ok else f'   (wanted {want})'}  [{ms:.0f} ms]")
    return fails


def speed_test(index) -> int:
    """30,000 extra file names: name search must stay instant."""
    import random
    from core.search import NameSearcher
    random.seed(3)
    words = "report invoice photo scan final draft notes budget plan trip summary letter backup copy v2 new old".split()
    rows = []
    for i in range(30000):
        name = "_".join(random.sample(words, 3)) + f"_{i}." + random.choice(["pdf", "zip", "mp4", "jpg", "docx"])
        rows.append((f"C:\\speed\\{name}", 1000, 1.7e9 - i))
    index.names_sync(rows, [])
    ns = NameSearcher(index)
    ns.search("warm up")
    worst = 0.0
    for q in ["budget", "trip summary", "q3_rev", "phoenix", "resme", "x"]:
        t = time.time()
        ns.search(q)
        worst = max(worst, (time.time() - t) * 1000)
    ok = worst < 250
    print(f"{'PASS' if ok else 'FAIL'}  name search over 30,000 extra names: worst {worst:.0f} ms")
    index.names_sync([], [r[0] for r in rows])
    return 0 if ok else 1


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="amf_test_"))
    os.environ["ASK_MY_FILES_HOME"] = str(tmp / "home")
    try:
        import make_fixtures
        make_fixtures.main(tmp / "files")
        from core import embed
        from core.config import db_path
        from core.db import Index
        from core.indexer import Indexer
        from core.search import Searcher

        print("semantic model:", "loaded" if embed.available() else f"NOT available ({embed.last_error()})")
        index = Index(db_path())
        t = time.time()
        Indexer(index, [str(tmp / "files")]).run_once()
        print(f"indexed {index.stats()} in {time.time() - t:.1f}s\n")

        s = Searcher(index)
        fails = 0
        for query, want in CASES:
            t = time.time()
            q, hits = s.search(query, now=NOW)
            ms = (time.time() - t) * 1000
            names = [h.name for h in hits]
            ok = bool(names) and names[0] == want
            fails += not ok
            rank = names.index(want) + 1 if want in names else "-"
            print(f"{'PASS' if ok else 'FAIL'}  {query!r:55} -> {names[0] if names else '(nothing)'}"
                  f"{'' if ok else f'   (wanted {want}, rank {rank})'}  [{ms:.0f} ms]")
        print()
        nfails = name_tests(index)
        sfails = speed_test(index)
        total = len(CASES) + len(NAME_CASES) + 1
        print(f"\n{total - fails - nfails - sfails}/{total} passed")
        index.con.close()
        return 1 if fails + nfails + sfails else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
