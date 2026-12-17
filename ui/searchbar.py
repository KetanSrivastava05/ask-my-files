"""The floating search bar: type what you remember, get files ranked by what's inside them."""
from __future__ import annotations

import ctypes
import datetime as dt
import html
import re
import traceback

from PySide6.QtCore import (QAbstractListModel, QEasingCurve, QEvent, QModelIndex, QObject, QPoint, QPropertyAnimation,
                            QRect, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QTextDocument
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QListView, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from core.extract import KIND_LABEL
from .qtutil import (ACCENT, CARD, EDGE, HOVER, SELECT, TEXT, TEXT_DIM, TEXT_FAINT, icon_font, kind_tile,
                     load_preview, open_file, reveal, rounded_thumb, short_path, ui_font)

WIDTH = 780
ROW_H = 94          # result with a text snippet
NAME_ROW_H = 62     # compact row: name matches, files without text
HEADER_H = 30
THUMB_S = 40
THUMB = 56
MAX_ROWS = 6
SHADOW = 18

EXAMPLES = ["rent agreement PDF from last March", "photo of the whiteboard with the diagram",
            "screenshot of the flight booking", "spreadsheet with the monthly budget"]

G_SEARCH, G_OPEN, G_FOLDER, G_SETTINGS = "", "", "", ""


# ------------------------------------------------------------------ background work
class _Sig(QObject):
    done = Signal(int, object, object)
    names = Signal(int, object)
    thumb = Signal(object, object)     # (path, side), QImage


class _SearchJob(QRunnable):
    def __init__(self, fn, seq, text, sig):
        super().__init__()
        self.fn, self.seq, self.text, self.sig = fn, seq, text, sig

    def run(self):
        try:
            q, hits = self.fn(self.text)
        except Exception:
            traceback.print_exc()
            q, hits = None, []
        self.sig.done.emit(self.seq, q, hits)


class _NameJob(QRunnable):
    def __init__(self, fn, seq, text, sig):
        super().__init__()
        self.fn, self.seq, self.text, self.sig = fn, seq, text, sig

    def run(self):
        try:
            hits = self.fn(self.text)
        except Exception:
            traceback.print_exc()
            hits = []
        self.sig.names.emit(self.seq, hits)


class _ThumbJob(QRunnable):
    def __init__(self, key, kind, px, sig):
        super().__init__()
        self.key, self.kind, self.px, self.sig = key, kind, px, sig

    def run(self):
        self.sig.thumb.emit(self.key, load_preview(self.key[0], self.kind, self.px))


# ------------------------------------------------------------------ list model + painting
class HitModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.hits = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.hits)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        h = self.hits[index.row()]
        if isinstance(h, str):                       # group header ("Files by name")
            return h if role in (Qt.DisplayRole, Qt.UserRole + 1) else None
        if role == Qt.DisplayRole:
            return h.name
        if role == Qt.UserRole:
            return h
        if role == Qt.ToolTipRole:
            return h.path
        return None

    def flags(self, index):
        if index.isValid() and isinstance(self.hits[index.row()], str):
            return Qt.NoItemFlags
        return super().flags(index)

    def is_header(self, row: int) -> bool:
        return 0 <= row < len(self.hits) and isinstance(self.hits[row], str)

    def row_height(self, row: int) -> int:
        h = self.hits[row]
        if isinstance(h, str):
            return HEADER_H
        return ROW_H if h.snippet else NAME_ROW_H

    def set_hits(self, hits):
        self.beginResetModel()
        self.hits = list(hits)
        self.endResetModel()


def _highlight(text: str, terms: list[str]) -> str:
    out = html.escape(text)
    stems = sorted({t[:max(3, len(t) - 2)] for t in terms if len(t) >= 2}, key=len, reverse=True)
    if stems:
        pat = re.compile(r"\b(" + "|".join(re.escape(html.escape(s)) for s in stems) + r")(\w*)", re.I)
        out = pat.sub(r'<span style="color:#1f1f24;font-weight:600;background:#fff3c4">\1\2</span>', out)
    return out


def _when(ts: float) -> str:
    if not ts:
        return ""
    d = dt.datetime.fromtimestamp(ts)
    today = dt.date.today()
    if d.date() == today:
        return "Today " + d.strftime("%H:%M").lstrip("0")
    if (today - d.date()).days == 1:
        return "Yesterday"
    if d.year == today.year:
        return d.strftime("%d %b").lstrip("0")
    return d.strftime("%d %b %Y").lstrip("0")


class HitDelegate(QStyledItemDelegate):
    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        self.hover_row = -1
        self.hover_btn = None
        self._doc = QTextDocument()
        self._doc.setDocumentMargin(0)
        self._doc.setDefaultFont(ui_font(12.5))

    def sizeHint(self, option, index):
        return QSize(WIDTH - 2 * SHADOW - 16, index.model().row_height(index.row()))

    def buttons(self, rect: QRect) -> dict[str, QRectF]:
        y = rect.top() + rect.height() - 40 if rect.height() >= ROW_H else rect.top() + (rect.height() - 30) / 2
        r = rect.right() - 14
        return {"folder": QRectF(r - 32, y, 32, 30), "open": QRectF(r - 32 - 6 - 32, y, 32, 30)}

    def paint(self, p: QPainter, option, index):
        h = index.data(Qt.UserRole)
        rect = option.rect
        if h is None:                                   # group header
            p.save()
            p.setFont(ui_font(11.5, QFont.DemiBold))
            p.setPen(TEXT_FAINT)
            p.drawText(QRect(rect.left() + 18, rect.top() + 4, rect.width() - 36, rect.height() - 4),
                       Qt.AlignLeft | Qt.AlignVCenter, index.data(Qt.UserRole + 1).upper())
            p.restore()
            return
        compact = rect.height() < ROW_H
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = index.row() == self.hover_row
        box = QRectF(rect).adjusted(4, 2, -4, -2)
        if selected or hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(SELECT if selected else HOVER)
            p.drawRoundedRect(box, 12, 12)
        if selected:
            p.setBrush(ACCENT)
            p.drawRoundedRect(QRectF(box.left(), box.top() + 22, 3.5, box.height() - 44), 2, 2)

        # thumbnail
        dpr = p.device().devicePixelRatioF() if p.device() else 1.0
        side = THUMB_S if compact else THUMB
        tx, ty = rect.left() + 16 + (THUMB - side) // 2, rect.top() + (rect.height() - side) // 2
        p.drawPixmap(tx, ty, self.bar.thumb_for(h, side, dpr))

        x = rect.left() + 16 + THUMB + 16
        top1 = rect.top() + (9 if compact else 12)
        top2 = rect.top() + (31 if compact else 34)
        right = rect.right() - 14
        date_w = 110
        # name
        p.setFont(ui_font(14.5, QFont.DemiBold))
        fm = QFontMetrics(p.font())
        p.setPen(TEXT)
        name_w = right - date_w - x
        if "name match" in h.why and fm.horizontalAdvance(h.name) <= name_w:
            self._draw_name(p, h, x, top1, name_w)        # matched part of the name in bold blue
        else:
            p.drawText(QRect(x, top1, name_w, 22), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(h.name, Qt.ElideMiddle, name_w))
        # date (top right)
        p.setFont(ui_font(11.5))
        p.setPen(TEXT_FAINT)
        if not (compact and (selected or hovered)):     # on small rows the buttons sit where the date is
            p.drawText(QRect(right - date_w, top1, date_w, 22), Qt.AlignRight | Qt.AlignVCenter, _when(h.date))
        # folder + reasons
        p.setFont(ui_font(11.5))
        fm2 = QFontMetrics(p.font())
        tags = [KIND_LABEL.get(h.kind, "")] + [w for w in h.why if w != "name match"]
        tag_txt = "  ·  ".join(t for t in tags if t)
        tag_w = fm2.horizontalAdvance(tag_txt) + 4
        show_btns = selected or hovered
        path_w = max(60, right - x - tag_w - (90 if not (compact and show_btns) else 110))
        p.setPen(TEXT_FAINT)
        p.drawText(QRect(x, top2, path_w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   fm2.elidedText(short_path(h.path), Qt.ElideMiddle, path_w))
        p.setPen(ACCENT)
        p.drawText(QRect(x + min(path_w, fm2.horizontalAdvance(short_path(h.path))) + 14, top2, tag_w, 18),
                   Qt.AlignLeft | Qt.AlignVCenter, tag_txt)
        # snippet
        snip_w = right - x - (84 if show_btns else 0)
        if h.snippet and not compact:
            self._doc.setTextWidth(snip_w)
            self._doc.setHtml(f'<div style="color:#6e6e78">{_highlight(h.snippet, h.terms)}</div>')
            p.save()
            p.translate(x, rect.top() + 55)
            lay = self._doc.firstBlock().layout()       # show exactly two lines
            clip_h = lay.lineAt(min(1, lay.lineCount() - 1)).rect().bottom() + 1 if lay.lineCount() else 38
            p.setClipRect(QRectF(0, 0, snip_w, clip_h))
            self._doc.drawContents(p, QRectF(0, 0, snip_w, clip_h))
            p.restore()
        # hover actions
        if show_btns:
            for key, r in self.buttons(rect).items():
                hot = self.hover_btn == key and hovered
                p.setPen(EDGE if not hot else ACCENT)
                p.setBrush(QColor(255, 255, 255) if not hot else QColor(225, 236, 255))
                p.drawRoundedRect(r, 8, 8)
                p.setPen(ACCENT if hot else TEXT_DIM)
                p.setFont(icon_font(15))
                p.drawText(r, Qt.AlignCenter, G_OPEN if key == "open" else G_FOLDER)
        p.restore()

    def _draw_name(self, p, h, x, y, w):
        low = h.name.lower()
        spans = []
        for t in h.terms:
            i = low.find(t)
            if i >= 0:
                spans.append((i, i + len(t)))
        out, pos = "", 0
        for a, b in sorted(spans):
            if a < pos:
                a = pos
            if a >= b:
                continue
            out += html.escape(h.name[pos:a]) + f'<span style="color:#0a66e6">{html.escape(h.name[a:b])}</span>'
            pos = b
        out += html.escape(h.name[pos:])
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(ui_font(14.5, QFont.DemiBold))
        doc.setHtml(f'<span style="color:#1f1f24">{out}</span>')
        p.save()
        p.translate(x, y + (22 - doc.size().height()) / 2)
        doc.drawContents(p, QRectF(0, 0, w, 24))
        p.restore()

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            h = index.data(Qt.UserRole)
            if h is None:
                return True
            for key, r in self.buttons(option.rect).items():
                if r.contains(event.position()):
                    self.bar.act(h, key)
                    return True
        return False


# ------------------------------------------------------------------ small widgets
class Chips(QWidget):
    """Pills showing what the search understood: 'PDF', 'March 2026'."""

    def __init__(self):
        super().__init__()
        self.items: list[str] = []
        self.setFont(ui_font(11.5, QFont.DemiBold))

    def set_items(self, items):
        self.items = [i for i in items if i]
        fm = QFontMetrics(self.font())
        self.setFixedWidth(sum(fm.horizontalAdvance(i) + 26 for i in self.items))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fm = QFontMetrics(self.font())
        x = 0
        for t in self.items:
            w = fm.horizontalAdvance(t) + 18
            r = QRectF(x, (self.height() - 24) / 2, w, 24)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(232, 240, 254))
            p.drawRoundedRect(r, 12, 12)
            p.setPen(ACCENT)
            p.drawText(r, Qt.AlignCenter, t)
            x += w + 8


class IconButton(QLabel):
    clicked = Signal()

    def __init__(self, glyph, tip):
        super().__init__(glyph)
        self.setFont(icon_font(16))
        self.setToolTip(tip)
        self.setFixedSize(34, 34)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QLabel{color:#8a8a93;border-radius:8px} QLabel:hover{background:#eef1f6;color:#0a66e6}")

    def mouseReleaseEvent(self, e):
        self.clicked.emit()


# ------------------------------------------------------------------ the bar
class SearchBar(QWidget):
    open_settings = Signal()

    def __init__(self, search_fn, name_fn=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Ask My Files")
        self.search_fn = search_fn
        self.name_fn = name_fn
        self.name_pool = QThreadPool(self)
        self.name_pool.setMaxThreadCount(1)
        self._names: list = []
        self._content: list = []
        self._content_pending = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)          # one search at a time; stale ones are skipped
        self.thumb_pool = QThreadPool(self)
        self.thumb_pool.setMaxThreadCount(2)
        self.sig = _Sig()
        self.sig.done.connect(self._on_results)
        self.sig.names.connect(self._on_names)
        self.sig.thumb.connect(self._on_thumb)
        self.seq = 0
        self._thumbs: dict[str, object] = {}
        self._thumb_pending: set[str] = set()
        self._last_text = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW - 6, SHADOW, SHADOW + 6)
        outer.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(22, 14, 14, 10)
        head.setSpacing(12)
        glyph = QLabel(G_SEARCH)
        glyph.setFont(icon_font(20))
        glyph.setStyleSheet("color:#0a66e6")
        head.addWidget(glyph)
        self.edit = QLineEdit()
        self.edit.setFont(ui_font(20))
        self.edit.setPlaceholderText("Describe the file you're looking for…")
        self.edit.setStyleSheet("QLineEdit{border:none;background:transparent;color:#1f1f24;"
                                "selection-background-color:#cfe0fc;selection-color:#1f1f24}")
        self.edit.setMinimumHeight(40)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)
        head.addWidget(self.edit, 1)
        self.chips = Chips()
        self.chips.setFixedHeight(40)
        head.addWidget(self.chips)
        gear = IconButton(G_SETTINGS, "Settings")
        gear.clicked.connect(lambda: (self.hide(), self.open_settings.emit()))
        head.addWidget(gear)
        outer.addLayout(head)

        self.line = QWidget()
        self.line.setFixedHeight(1)
        self.line.setStyleSheet("background:#e6e6eb")
        outer.addWidget(self.line)

        self.view = QListView()
        self.model = HitModel()
        self.view.setModel(self.model)
        self.delegate = HitDelegate(self)
        self.view.setItemDelegate(self.delegate)
        self.view.setMouseTracking(True)
        self.view.setFrameShape(QListView.NoFrame)
        self.view.setUniformItemSizes(False)
        self.view.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setFocusPolicy(Qt.NoFocus)
        self.view.setStyleSheet("""
            QListView{background:transparent;outline:none;padding:6px 6px}
            QScrollBar:vertical{width:8px;background:transparent;margin:4px 2px}
            QScrollBar::handle:vertical{background:#d4d4da;border-radius:3px;min-height:30px}
            QScrollBar::add-line,QScrollBar::sub-line{height:0}""")
        self.view.doubleClicked.connect(lambda ix: self.act(ix.data(Qt.UserRole), "open"))
        self.view.viewport().installEventFilter(self)
        outer.addWidget(self.view)

        self.empty = QLabel()
        self.empty.setWordWrap(True)
        self.empty.setTextFormat(Qt.RichText)
        self.empty.setFont(ui_font(13))
        self.empty.setStyleSheet("color:#6e6e78;padding:14px 26px 6px 26px")
        self.empty.linkActivated.connect(lambda t: (self.edit.setText(t), self.edit.setFocus()))
        outer.addWidget(self.empty)

        foot = QHBoxLayout()
        foot.setContentsMargins(24, 6, 22, 12)
        self.hints = QLabel("<b>↵</b> open &nbsp;&nbsp; <b>Ctrl+↵</b> show in folder &nbsp;&nbsp; <b>Esc</b> close")
        self.hints.setFont(ui_font(11.5))
        self.hints.setStyleSheet("color:#9a9aa3")
        self.status = QLabel("")
        self.status.setFont(ui_font(11.5))
        self.status.setStyleSheet("color:#9a9aa3")
        foot.addWidget(self.hints)
        foot.addStretch()
        foot.addWidget(self.status)
        outer.addLayout(foot)

        self._debounce = QTimer(self, singleShot=True, interval=170, timeout=self._run)
        self._name_debounce = QTimer(self, singleShot=True, interval=25, timeout=self._run_names)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(120)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._show_tips()
        self._resize()

    # ------------------------------------------------------------ showing
    def popup(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        self._resize()
        self.move(g.center().x() - self.width() // 2, g.top() + int(g.height() * 0.18))
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        try:  # the hotkey lets us take the foreground; make sure Windows agrees
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass
        self.edit.setFocus()
        self.edit.selectAll()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def toggle(self):
        if self.isVisible() and self.isActiveWindow():
            self.hide()
        else:
            self.popup()

    def set_status(self, text: str):
        self.status.setText(text)

    def set_hint(self, html_text: str | None):
        """Extra line in the empty state (e.g. 'smart search model missing')."""
        self._notice = html_text
        if not self.model.hits:
            self._show_tips()

    _notice = None

    def _show_tips(self, no_results: bool = False):
        links = " &nbsp;·&nbsp; ".join(f'<a href="{e}" style="color:#0a66e6;text-decoration:none">{e}</a>'
                                         for e in EXAMPLES)
        if no_results:
            head = ("<b style='color:#1f1f24'>Nothing found.</b> Try other words for what's inside the file, "
                    "or fewer details. Files still being indexed show up once they're read.")
        else:
            head = "Describe what's <b style='color:#1f1f24'>inside</b> the file - words, topic, type, roughly when.<br>"
        extra = f"<br><br>{self._notice}" if self._notice else ""
        self.empty.setText(f"{head}<br><span style='color:#9a9aa3'>Try:</span> {links}{extra}")
        self.empty.show()
        self.view.hide()

    def _resize(self):
        n = self.model.rowCount()
        body = min(sum(self.model.row_height(r) for r in range(n)), MAX_ROWS * ROW_H) + 14 if n else 0
        self.view.setFixedHeight(body if n else 0)
        h = SHADOW * 2 + 66 + 1 + (body if n else self.empty.heightForWidth(WIDTH - 2 * SHADOW - 52) + 24) + 40
        self.setFixedSize(WIDTH, h)

    # ------------------------------------------------------------ searching
    def _on_text(self, _):
        self._debounce.start()
        if self.name_fn:
            self._name_debounce.start()

    def _run_names(self):
        text = self.edit.text().strip()
        if text:
            self.name_pool.clear()
            self.name_pool.start(_NameJob(self.name_fn, self.seq + 1 if text != self._last_text else self.seq,
                                          text, self.sig))

    def _on_names(self, seq, hits):
        # names belong to the text being typed; drop them if the user has moved on
        if seq < self.seq:
            return
        self._names = hits
        self._render()

    def _run(self):
        text = self.edit.text().strip()
        if text == self._last_text:
            return
        self._last_text = text
        self.seq += 1
        self._content_pending = bool(text)
        if not text:
            self._names, self._content = [], []
            self.model.set_hits([])
            self.chips.set_items([])
            self._show_tips()
            self._resize()
            return
        self.pool.clear()
        self.pool.start(_SearchJob(self.search_fn, self.seq, text, self.sig))

    def _on_results(self, seq, q, hits):
        if seq != self.seq:
            return
        chips = []
        if q is not None:
            chips = [KIND_LABEL.get(k, k) if k != "image" else ("Screenshot" if q.screenshot else "Photo/Image")
                     for k in sorted(q.kinds)]
            if q.date_label:
                chips.append(q.date_label[:1].upper() + q.date_label[1:])
        self.chips.set_items(chips)
        self._content = hits
        self._content_pending = False
        self._render()

    def _render(self):
        """Merge the two result groups: file-name matches on top, content matches below."""
        names = self._names
        seen = {h.path.lower() for h in names}
        content = [h for h in self._content if h.path.lower() not in seen]
        items = []
        if names:
            items += ["Files by name"] + names
        if content:
            if names:
                items.append("Matching content")
            items += content
        elif names and self._content_pending:
            items.append("Searching inside files…")
        if not items:
            if not self._content_pending:
                self.model.set_hits([])
                self._show_tips(no_results=True)
                self._resize()
            return
        cur = self.current()
        cur_path = cur.path if cur else None
        self.model.set_hits(items)
        self.empty.hide()
        self.view.show()
        rows = [r for r, h in enumerate(items) if not isinstance(h, str)]
        keep = next((r for r in rows if items[r].path == cur_path), None)
        self.view.setCurrentIndex(self.model.index(keep if keep is not None else rows[0]))
        if keep is None:
            self.view.scrollToTop()
        self._resize()

    # ------------------------------------------------------------ thumbnails
    def thumb_for(self, h, side, dpr):
        key = (h.path, side)
        pm = self._thumbs.get(key)
        if pm is not None:
            return pm
        if h.kind == "other":                     # zip, exe, mp4…: the Windows icon for that file
            from PySide6.QtCore import QFileInfo
            from PySide6.QtWidgets import QFileIconProvider
            icon = QFileIconProvider().icon(QFileInfo(h.path))
            pm = icon.pixmap(QSize(side, side), dpr) if not icon.isNull() else None
            if pm is not None and not pm.isNull():
                self._thumbs[key] = pm
                return pm
        tile = kind_tile(h.kind, "." + h.name.rsplit(".", 1)[-1] if "." in h.name else "", side, dpr)
        if h.kind in ("image", "pdf"):
            if key not in self._thumb_pending:
                self._thumb_pending.add(key)
                self._thumb_dpr = dpr
                self.thumb_pool.start(_ThumbJob(key, h.kind, int(side * dpr), self.sig))
            return tile
        self._thumbs[key] = tile
        return tile

    def _on_thumb(self, key, img):
        self._thumb_pending.discard(key)
        path, side = key
        h = next((x for x in self.model.hits if not isinstance(x, str) and x.path == path), None)
        dpr = getattr(self, "_thumb_dpr", 1.0)
        if img is None or img.isNull():
            if h:
                self._thumbs[key] = kind_tile(h.kind, "", side, dpr)
        else:
            self._thumbs[key] = rounded_thumb(img, side, dpr, top_align=(h is not None and h.kind == "pdf"))
        if len(self._thumbs) > 400:
            self._thumbs.clear()
        self.view.viewport().update()

    # ------------------------------------------------------------ actions
    def act(self, h, what: str):
        if h is None:
            return
        try:
            (open_file if what == "open" else reveal)(h.path)
        except OSError:
            pass
        self.hide()

    def current(self):
        ix = self.view.currentIndex()
        return ix.data(Qt.UserRole) if ix.isValid() and self.view.isVisible() else None

    def eventFilter(self, obj, e):
        if not hasattr(self, "view"):      # still building the widgets
            return False
        if obj is self.edit and e.type() == QEvent.KeyPress:
            k = e.key()
            n = self.model.rowCount()
            if k in (Qt.Key_Down, Qt.Key_Up) and n:
                row = self.view.currentIndex().row()
                step = 1 if k == Qt.Key_Down else -1
                for _ in range(n):                       # skip group headers
                    row = (row + step) % n
                    if not self.model.is_header(row):
                        break
                self.view.setCurrentIndex(self.model.index(row))
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                if self._debounce.isActive() and self.current() is None:   # typed and hit Enter at once
                    self._debounce.stop()
                    self._run()
                    return True
                self.act(self.current(), "folder" if e.modifiers() & Qt.ControlModifier else "open")
                return True
            if k == Qt.Key_Escape:
                if self.edit.text():
                    self.edit.clear()
                else:
                    self.hide()
                return True
        if obj is self.view.viewport():
            if e.type() == QEvent.MouseMove:
                ix = self.view.indexAt(e.position().toPoint())
                row = ix.row() if ix.isValid() else -1
                btn = None
                if ix.isValid():
                    for key, r in self.delegate.buttons(self.view.visualRect(ix)).items():
                        if r.contains(e.position()):
                            btn = key
                if (row, btn) != (self.delegate.hover_row, self.delegate.hover_btn):
                    self.delegate.hover_row, self.delegate.hover_btn = row, btn
                    self.view.viewport().setCursor(Qt.PointingHandCursor if btn else Qt.ArrowCursor)
                    self.view.viewport().update()
            elif e.type() == QEvent.Leave:
                self.delegate.hover_row = -1
                self.view.viewport().update()
        return super().eventFilter(obj, e)

    def changeEvent(self, e):
        # click anywhere else -> go away, like the Start menu
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            QTimer.singleShot(0, lambda: None if self.isActiveWindow() or QApplication.activePopupWidget() else self.hide())
        super().changeEvent(e)

    # ------------------------------------------------------------ look
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(SHADOW, SHADOW - 6, -SHADOW, -SHADOW - 6)
        for i in range(SHADOW):  # soft shadow
            a = int(5 * (1 - i / SHADOW) ** 1.5) + 1
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, a))
            p.drawRoundedRect(r.adjusted(-i, -i + 4, i, i + 6), 18 + i, 18 + i)
        p.setBrush(CARD)
        p.setPen(EDGE)
        p.drawRoundedRect(r, 18, 18)
