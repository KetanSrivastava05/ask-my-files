"""Shared look: colours, fonts, file-type tiles, thumbnails."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QImageReader, QPainter, QPainterPath, QPixmap

ACCENT = QColor(10, 102, 230)
TEXT = QColor(31, 31, 36)
TEXT_DIM = QColor(110, 110, 120)
TEXT_FAINT = QColor(150, 150, 160)
CARD = QColor(251, 251, 252)
EDGE = QColor(222, 222, 228)
SELECT = QColor(232, 240, 254)
HOVER = QColor(243, 245, 249)

KIND_STYLE = {   # tile colour, label
    "pdf": (QColor(222, 59, 52), "PDF"),
    "doc": (QColor(43, 103, 207), "DOC"),
    "slides": (QColor(221, 102, 36), "PPT"),
    "sheet": (QColor(30, 132, 73), "XLS"),
    "text": (QColor(96, 104, 120), "TXT"),
    "image": (QColor(132, 76, 196), "IMG"),
}

_icon_family = None


def icon_font(px: float) -> QFont:
    """Windows 11 'Segoe Fluent Icons' (falls back to Windows 10 'Segoe MDL2 Assets')."""
    global _icon_family
    if _icon_family is None:
        fams = set(QFontDatabase.families())
        _icon_family = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), "")
    f = QFont(_icon_family)
    f.setPixelSize(int(px))
    return f


def ui_font(px: float, weight=QFont.Normal) -> QFont:
    fam = "Segoe UI Variable Text" if "Segoe UI Variable Text" in QFontDatabase.families() else "Segoe UI"
    f = QFont(fam)
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(weight)
    return f


def kind_tile(kind: str, ext: str, side: int, dpr: float = 1.0) -> QPixmap:
    """A rounded coloured square with the file type, used when there is no preview."""
    color, label = KIND_STYLE.get(kind, (QColor(120, 120, 130), "FILE"))
    if ext and kind in ("doc", "text", "sheet", "other"):
        label = ext.lstrip(".").upper()[:4]
    pm = QPixmap(int(side * dpr), int(side * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(2, 2, side - 4, side - 4)
    light = QColor(color)
    light.setAlpha(28)
    p.setPen(Qt.NoPen)
    p.setBrush(light)
    p.drawRoundedRect(r, 10, 10)
    # a little page with folded corner
    w, h = side * 0.46, side * 0.58
    x, y = (side - w) / 2, side * 0.14
    fold = w * 0.3
    page = QPainterPath()
    page.moveTo(x, y)
    page.lineTo(x + w - fold, y)
    page.lineTo(x + w, y + fold)
    page.lineTo(x + w, y + h)
    page.lineTo(x, y + h)
    page.closeSubpath()
    p.setBrush(QColor(255, 255, 255))
    p.setPen(color.lighter(130))
    p.drawPath(page)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(QRectF(side * 0.16, side * 0.56, side * 0.68, side * 0.26), 4, 4)
    p.setPen(QColor(255, 255, 255))
    p.setFont(ui_font(side * 0.17, QFont.Bold))
    p.drawText(QRectF(side * 0.16, side * 0.56, side * 0.68, side * 0.26), Qt.AlignCenter, label)
    p.end()
    return pm


def load_preview(path: str, kind: str, side: int) -> QImage:
    """Runs in a worker thread: a small QImage preview of an image or a PDF's first page (or null)."""
    box = QSize(side, side)
    try:
        if kind == "image":
            r = QImageReader(path)
            r.setAutoTransform(True)
            sz = r.size()
            if sz.isValid():
                r.setScaledSize(sz.scaled(box, Qt.KeepAspectRatioByExpanding))
            return r.read()
        if kind == "pdf":
            import pymupdf
            with pymupdf.open(path) as doc:
                page = doc[0]
                zoom = side / min(page.rect.width, page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                return QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
    except Exception:
        pass
    return QImage()


def rounded_thumb(img: QImage, side: int, dpr: float, top_align: bool = False) -> QPixmap:
    pm = QPixmap(int(side * dpr), int(side * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(1, 1, side - 2, side - 2), 10, 10)
    p.setClipPath(clip)
    p.fillRect(QRectF(0, 0, side, side), QColor(255, 255, 255))
    s = img.size().scaled(QSize(side, side), Qt.KeepAspectRatioByExpanding)
    x = (side - s.width()) / 2
    y = 0 if top_align else (side - s.height()) / 2
    p.drawImage(QRectF(x, y, s.width(), s.height()), img)
    p.setClipping(False)
    p.setPen(EDGE)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(1, 1, side - 2, side - 2), 10, 10)
    p.end()
    return pm


def reveal(path: str):
    """Open Explorer with the file selected."""
    subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])


def open_file(path: str):
    os.startfile(os.path.normpath(path))


def short_path(path: str) -> str:
    """C:\\Users\\name\\Downloads\\x\\file.pdf -> Downloads › x"""
    home = str(Path.home()).lower()
    folder = str(Path(path).parent)
    if folder.lower().startswith(home):
        folder = folder[len(home):].lstrip("\\")
        folder = folder.replace("OneDrive\\", "", 1) if folder.lower().startswith("onedrive\\") else folder
    return folder.replace("\\", "  ›  ")
