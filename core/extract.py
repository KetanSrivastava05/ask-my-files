"""Get the words out of a file.

extract() returns the text it can read directly, plus any pictures that still
need OCR (photos, screenshots, scanned PDF pages).  The indexer OCRs those in
batches so one PowerShell process can handle many images.
"""
from __future__ import annotations

import datetime as dt
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

KINDS = {
    "pdf": {".pdf"},
    "doc": {".docx", ".docm", ".odt", ".rtf"},
    "slides": {".pptx", ".pptm"},
    "sheet": {".xlsx", ".xlsm", ".csv"},
    "text": {".txt", ".md", ".markdown", ".log", ".json", ".xml", ".html", ".htm", ".ini", ".cfg", ".yaml", ".yml",
             ".py", ".js", ".ts", ".java", ".c", ".cpp", ".cs", ".sql", ".bat", ".ps1"},
    "image": {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"},
}
EXT_KIND = {ext: kind for kind, exts in KINDS.items() for ext in exts}
KIND_LABEL = {"pdf": "PDF", "doc": "Document", "slides": "Slides", "sheet": "Spreadsheet", "text": "Text",
              "image": "Image"}

MAX_TEXT = 400_000            # characters kept per file
MAX_OCR_PAGES = 12            # scanned PDF pages OCR'd per file
MIN_IMAGE_SIDE = 200          # smaller images are icons / emoji, not worth OCR


def kind_of(path: str | Path) -> str | None:
    return EXT_KIND.get(Path(path).suffix.lower())


@dataclass
class Extracted:
    text: str = ""
    ocr: list = field(default_factory=list)      # PIL images still to OCR
    date: float | None = None                    # better "when" than mtime (photo taken, document created)
    pages: int = 0


def extract(path: str | Path, ocr: bool = True) -> Extracted:
    path = Path(path)
    kind = kind_of(path)
    fn = {"pdf": _pdf, "doc": _doc, "slides": _pptx, "sheet": _sheet, "text": _text, "image": _image}.get(kind)
    if fn is None:
        return Extracted()
    ex = fn(path, ocr) if kind in ("pdf", "image") else fn(path)
    ex.text = _clean(ex.text)[:MAX_TEXT]
    return ex


def _clean(s: str) -> str:
    s = s.replace("\x00", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


# ----------------------------------------------------------------- PDF
def _pdf(path: Path, ocr: bool) -> Extracted:
    import pymupdf
    ex = Extracted()
    parts = []
    with pymupdf.open(path) as doc:
        ex.pages = doc.page_count
        ex.date = _pdf_date(doc.metadata or {})
        for page in doc:
            t = page.get_text("text")
            if len(t.strip()) < 25 and ocr and len(ex.ocr) < MAX_OCR_PAGES and page.get_images():
                # scanned page: render it and OCR later
                zoom = min(2.0, 2400 / max(page.rect.width, page.rect.height))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                from PIL import Image
                ex.ocr.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            parts.append(t)
            if sum(map(len, parts)) > MAX_TEXT:
                break
        title = (doc.metadata or {}).get("title") or ""
    ex.text = (title + "\n" if title else "") + "\n".join(parts)
    return ex


def _pdf_date(meta: dict) -> float | None:
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", meta.get("creationDate") or "")
    if m:
        try:
            return dt.datetime(int(m[1]), int(m[2]), int(m[3])).timestamp()
        except ValueError:
            pass
    return None


# ----------------------------------------------------------------- Office
def _doc(path: Path) -> Extracted:
    ext = path.suffix.lower()
    if ext == ".rtf":
        raw = path.read_text("latin-1", errors="ignore")
        return Extracted(text=re.sub(r"\\[a-z]+-?\d* ?|[{}]", " ", raw))
    if ext == ".odt":
        with zipfile.ZipFile(path) as z:
            xml = z.read("content.xml").decode("utf-8", "ignore")
        return Extracted(text=re.sub(r"<[^>]+>", " ", xml.replace("</text:p>", "\n")))
    import docx
    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    for s in d.sections:
        parts += [p.text for p in s.header.paragraphs] + [p.text for p in s.footer.paragraphs]
    ex = Extracted(text="\n".join(parts))
    cp = d.core_properties
    if cp.title:
        ex.text = cp.title + "\n" + ex.text
    if cp.created:
        ex.date = cp.created.timestamp()
    return ex


def _pptx(path: Path) -> Extracted:
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
        if slide.has_notes_slide:
            parts.append(slide.notes_slide.notes_text_frame.text)
    return Extracted(text="\n".join(parts), pages=len(prs.slides))


def _sheet(path: Path) -> Extracted:
    if path.suffix.lower() == ".csv":
        return _text(path)
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts, size = [], 0
    try:
        for ws in wb.worksheets:
            parts.append(f"[{ws.title}]")
            for row in ws.iter_rows(values_only=True):
                line = " | ".join(str(v) for v in row if v is not None)
                if line:
                    parts.append(line)
                    size += len(line)
                if size > MAX_TEXT:
                    break
    finally:
        wb.close()
    return Extracted(text="\n".join(parts))


# ----------------------------------------------------------------- text
def _text(path: Path) -> Extracted:
    raw = path.read_bytes()[: MAX_TEXT * 2]
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", errors="ignore")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            # cut mid-character at the size limit, or not UTF-8 at all
            text = raw.decode("utf-8-sig", errors="ignore") if e.start > len(raw) - 4 else raw.decode("cp1252", "ignore")
    if path.suffix.lower() in (".html", ".htm", ".xml"):
        text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
    return Extracted(text=text)


# ----------------------------------------------------------------- images
def _image(path: Path, ocr: bool) -> Extracted:
    from PIL import Image, ImageOps
    ex = Extracted()
    with Image.open(path) as im:
        ex.date = _exif_date(im)
        if ocr and min(im.size) >= MIN_IMAGE_SIDE:
            im.seek(0)
            img = ImageOps.exif_transpose(im)
            img.thumbnail((4000, 4000))
            ex.ocr.append(img.convert("RGB"))
    return ex


def _exif_date(im) -> float | None:
    try:
        exif = im.getexif()
        raw = exif.get_ifd(0x8769).get(0x9003) or exif.get(0x0132)   # DateTimeOriginal, DateTime
        if raw:
            return dt.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    return None
