"""Ties it together: tray icon, global hotkey, search bar, background indexer."""
from __future__ import annotations

import os
import sys
import winreg
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core import embed
from core.config import APP_ID, Settings, data_dir, db_path
from core.db import Index
from core.indexer import Indexer
from core.search import NameSearcher, Searcher
from .hotkey import PRESETS, GlobalHotkey
from .searchbar import SearchBar
from .settings import SettingsDialog

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def app_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 256):
        icon.addPixmap(app_icon_pixmap(s))
    return icon


def app_icon_pixmap(size: int = 64) -> QPixmap:
    """A document with a magnifying glass, in the Convert App blue."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 64, size / 64)
    page = QPainterPath()
    page.moveTo(10, 6)
    page.lineTo(36, 6)
    page.lineTo(48, 18)
    page.lineTo(48, 58)
    page.lineTo(10, 58)
    page.closeSubpath()
    p.setPen(QPen(QColor(190, 190, 200), 2))
    p.setBrush(QColor(250, 250, 251))
    p.drawPath(page)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(200, 204, 214))
    for y in (24, 32, 40):
        p.drawRoundedRect(QRectF(17, y, 22, 3.5), 1.5, 1.5)
    blue = QColor(10, 102, 230)
    p.setPen(QPen(blue, 6, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(QColor(255, 255, 255, 230))
    p.drawEllipse(QPointF(38, 38), 11, 11)
    p.drawLine(QPointF(46, 46), QPointF(56, 56))
    p.end()
    return pm


class Controller(QObject):
    progress = Signal(dict)

    def __init__(self, app: QApplication, server=None):
        super().__init__()
        self.app = app
        self.settings = Settings()
        self.index = Index(db_path())
        self.searcher = Searcher(self.index)

        self.names = NameSearcher(self.index)
        self.bar = SearchBar(self.searcher.search, self.names.search)
        self.bar.open_settings.connect(self.show_settings)

        self.hotkey = GlobalHotkey(app)
        self.hotkey.pressed.connect(self.bar.toggle)
        self.hotkey_ok = self.hotkey.register(self.settings.get("hotkey"))
        if not self.hotkey_ok:  # taken by another app: try the other presets
            for alt in PRESETS:
                if self.hotkey.register(alt):
                    self.settings.set("hotkey", alt)
                    self.hotkey_ok = True
                    break

        if server is not None:   # a second launch asks us to show the bar
            server.newConnection.connect(lambda: (server.nextPendingConnection(), self.bar.popup()))

        self.progress.connect(self._on_progress)
        self.indexer = Indexer(self.index, self.settings.get("folders"), ocr=self.settings.get("ocr_images"),
                               on_progress=self.progress.emit)
        if self.settings.get("paused"):
            self.indexer.paused.set()

        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(f"Ask My Files - press {self.hotkey.combo or 'the tray icon'} to search")
        self.tray.setContextMenu(self._menu())
        self.tray.activated.connect(self._tray_click)
        self.tray.show()

        # Load the model and start indexing once the tray is up (keeps startup snappy).
        QTimer.singleShot(300, self._start_background)
        self.app.aboutToQuit.connect(self.shutdown)

        if not self.settings.get("welcomed"):
            self.settings.set("welcomed", True)
            QTimer.singleShot(900, lambda: self.tray.showMessage(
                "Ask My Files is running",
                f"Press {self.hotkey.combo} and describe a file. It's reading your folders in the background - "
                "nothing leaves this PC.", app_icon(), 9000))

    def _start_background(self):
        if not embed.available():
            self.bar.set_hint("<span style='color:#b35c00'>Smart search model not found - only exact words will "
                              "match. Run <b>setup.bat</b> once to install it.</span>")
        self.indexer.start()

    # ------------------------------------------------------------ tray
    def _menu(self) -> QMenu:
        m = QMenu()
        self.act_search = m.addAction("Search…", self.bar.popup)
        f = self.act_search.font()
        f.setBold(True)
        self.act_search.setFont(f)
        self.act_status = m.addAction("Starting…")
        self.act_status.setEnabled(False)
        m.addSeparator()
        self.act_pause = QAction("Pause indexing", m, checkable=True, checked=self.settings.get("paused"))
        self.act_pause.toggled.connect(self.set_paused)
        m.addAction(self.act_pause)
        m.addAction("Settings…", self.show_settings)
        m.addSeparator()
        m.addAction("Quit", self.app.quit)
        self._menu_ref = m
        return m

    def _tray_click(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.bar.popup()

    def set_paused(self, on: bool):
        self.settings.set("paused", on)
        self.indexer.set_paused(on)
        if self.act_pause.isChecked() != on:
            self.act_pause.setChecked(on)

    def _on_progress(self, st: dict):
        stats = self.index.stats()
        phase = st.get("phase")
        if phase == "paused":
            text = f"Indexing paused · {stats['files']:,} files"
        elif phase == "scanning":
            text = f"Looking for new files… · {stats['files']:,} indexed"
        elif phase == "understanding":
            text = f"{stats['files']:,} files indexed · improving smart search ({st.get('queued', 0):,} left)"
        elif phase == "indexing":
            text = f"Reading files… {st.get('queued', 0):,} to go · {stats['files']:,} indexed"
        else:
            text = f"{stats['files']:,} files indexed"
        self.bar.set_status(text)
        self.act_status.setText(text)
        self.tray.setToolTip(f"Ask My Files - {self.hotkey.combo}\n{text}")

    # ------------------------------------------------------------ settings
    def show_settings(self):
        dlg = SettingsDialog(self.settings, self.autostart_enabled(), self.index.stats(), embed.available(),
                             self.hotkey_ok)
        dlg.rebuild.connect(self.rebuild)
        dlg.exec()
        folders = dlg.folders()
        if folders != self.settings.get("folders"):
            self.settings.set("folders", folders)
            self.indexer.set_folders(folders)
        if dlg.ocr.isChecked() != self.settings.get("ocr_images"):
            self.settings.set("ocr_images", dlg.ocr.isChecked())
            self.indexer.ocr = dlg.ocr.isChecked()
        if dlg.pause.isChecked() != self.settings.get("paused"):
            self.set_paused(dlg.pause.isChecked())
        combo = dlg.hotkey.currentText()
        if combo != self.hotkey.combo:
            old = self.hotkey.combo
            if self.hotkey.register(combo):
                self.settings.set("hotkey", combo)
                self.hotkey_ok = True
            else:
                if old:
                    self.hotkey.register(old)
                self.tray.showMessage("Shortcut not available", f"{combo} is used by another app.",
                                      QSystemTrayIcon.Warning, 6000)
        if dlg.autostart.isChecked() != self.autostart_enabled():
            self.set_autostart(dlg.autostart.isChecked())

    def rebuild(self):
        self.index.clear()
        self.indexer.rescan()

    def autostart_enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, APP_ID)
                return True
        except OSError:
            return False

    def set_autostart(self, on: bool):
        exe = Path(sys.executable)
        if "python" in exe.name.lower():
            pyw = exe.with_name("pythonw.exe")
            cmd = f'"{pyw if pyw.exists() else exe}" "{Path(__file__).resolve().parent.parent / "main.py"}"'
        else:  # packaged .exe
            cmd = f'"{exe}"'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_ID)
                except OSError:
                    pass

    def shutdown(self):
        self.hotkey.unregister()
        self.indexer.stop()
