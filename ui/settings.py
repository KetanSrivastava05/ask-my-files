"""Settings window: which folders, OCR, pause, hotkey, start with Windows."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QMessageBox, QPushButton, QVBoxLayout)

from .hotkey import PRESETS
from .qtutil import ui_font

CSS = """
QDialog { background: #fbfbfc; }
QDialog, QCheckBox, QListWidget, QComboBox, QLabel { color: #1f1f24; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #a9a9b3; border-radius: 4px; background: white; }
QCheckBox::indicator:checked { background: #0a66e6; border-color: #0a66e6; image: none; }
QComboBox QAbstractItemView { background: white; color: #1f1f24; selection-background-color: #e8f0fe;
                              selection-color: #1f1f24; border: 1px solid #dcdce2; }
QLabel { color: #1f1f24; }
QLabel#h { font-size: 15px; font-weight: 600; margin-top: 8px; }
QLabel#sub { color: #6e6e78; font-size: 12px; }
QListWidget { border: 1px solid #dcdce2; border-radius: 8px; background: white; padding: 4px; font-size: 13px; }
QListWidget::item { padding: 6px 6px; border-radius: 6px; }
QListWidget::item:selected { background: #e8f0fe; color: #1f1f24; }
QPushButton { background: #f1f1f4; border: 1px solid #dcdce2; border-radius: 7px; padding: 6px 14px;
              color: #2b2b30; font-size: 13px; }
QPushButton:hover { background: #e7eeff; border-color: #a8c1f0; }
QPushButton#primary { background: #0a66e6; color: white; border-color: #0a66e6; }
QPushButton#primary:hover { background: #0857c4; }
QCheckBox { font-size: 13px; spacing: 8px; padding: 3px 0; }
QComboBox { border: 1px solid #dcdce2; border-radius: 7px; padding: 5px 10px; background: white; font-size: 13px; }
"""


class SettingsDialog(QDialog):
    folders_changed = Signal(list)
    rebuild = Signal()

    def __init__(self, settings, autostart_on: bool, stats: dict, model_ok: bool, hotkey_ok: bool):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Ask My Files - Settings")
        self.setStyleSheet(CSS)
        self.setFont(ui_font(13))
        self.setMinimumWidth(560)
        self.settings = settings
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 18, 24, 20)
        v.setSpacing(6)

        v.addWidget(QLabel("Folders to search", objectName="h"))
        v.addWidget(QLabel("Files inside these folders (and their sub-folders) are read and indexed on this PC only.",
                           objectName="sub"))
        self.list = QListWidget()
        self.list.addItems(settings.get("folders"))
        self.list.setMinimumHeight(150)
        v.addWidget(self.list)
        row = QHBoxLayout()
        add = QPushButton("Add folder…")
        add.clicked.connect(self._add)
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch()
        v.addLayout(row)

        v.addWidget(QLabel("Indexing", objectName="h"))
        self.ocr = QCheckBox("Read text in photos, screenshots and scanned PDFs (Windows OCR)")
        self.ocr.setChecked(settings.get("ocr_images"))
        v.addWidget(self.ocr)
        self.pause = QCheckBox("Pause indexing")
        self.pause.setChecked(settings.get("paused"))
        v.addWidget(self.pause)
        status = (f"{stats['files']:,} files indexed, {stats['with_text']:,} with readable text.  "
                  + ("Smart (meaning) search is on." if model_ok else
                     "Smart search model not installed - run setup.bat; word search still works."))
        v.addWidget(QLabel(status, objectName="sub", wordWrap=True))

        v.addWidget(QLabel("General", objectName="h"))
        hk = QHBoxLayout()
        hk.addWidget(QLabel("Search shortcut"))
        self.hotkey = QComboBox()
        self.hotkey.addItems(PRESETS)
        cur = settings.get("hotkey")
        if cur not in PRESETS:
            self.hotkey.addItem(cur)
        self.hotkey.setCurrentText(cur)
        hk.addWidget(self.hotkey)
        if not hotkey_ok:
            warn = QLabel("in use by another app - pick another")
            warn.setStyleSheet("color:#c0392b;font-size:12px")
            hk.addWidget(warn)
        hk.addStretch()
        v.addLayout(hk)
        self.autostart = QCheckBox("Start with Windows")
        self.autostart.setChecked(autostart_on)
        v.addWidget(self.autostart)

        v.addSpacing(10)
        bottom = QHBoxLayout()
        rebuild = QPushButton("Rebuild index")
        rebuild.setToolTip("Forget everything and read all files again")
        rebuild.clicked.connect(self._rebuild)
        bottom.addWidget(rebuild)
        bottom.addStretch()
        ok = QPushButton("Done", objectName="primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        bottom.addWidget(ok)
        v.addLayout(bottom)

    def _add(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder to search", os.path.expanduser("~"))
        if d:
            d = os.path.normpath(d)
            if d not in self.folders():
                self.list.addItem(d)

    def _remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def _rebuild(self):
        if QMessageBox.question(self, "Rebuild index",
                                "Forget the current index and read every file again? Searching keeps working "
                                "while it rebuilds, with fewer results at first.") == QMessageBox.Yes:
            self.rebuild.emit()

    def folders(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]
