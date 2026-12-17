"""System-wide hotkey (RegisterHotKey) delivered through Qt's native event filter."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

WM_HOTKEY = 0x0312
MOD = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
VK = {"space": 0x20, "f": 0x46, "k": 0x4B, "/": 0xBF}
user32 = ctypes.windll.user32

PRESETS = ["Ctrl+Alt+Space", "Ctrl+Shift+Space", "Win+Shift+F", "Ctrl+Alt+K"]


def parse(combo: str) -> tuple[int, int]:
    mods, vk = 0, 0
    for part in combo.lower().replace(" ", "").split("+"):
        if part in MOD:
            mods |= MOD[part]
        else:
            vk = VK.get(part) or ord(part.upper()[0])
    return mods, vk


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.owner.ID:
                self.owner.pressed.emit()
                return True, 0
        return False, 0


class GlobalHotkey(QObject):
    """Registered on the GUI thread's message queue (hwnd=None)."""
    ID = 0xA5F1
    pressed = Signal()

    def __init__(self, app):
        super().__init__()
        self._filter = _Filter(self)
        app.installNativeEventFilter(self._filter)
        self.combo = ""

    def register(self, combo: str) -> bool:
        self.unregister()
        mods, vk = parse(combo)
        ok = bool(user32.RegisterHotKey(None, self.ID, mods | MOD_NOREPEAT, vk))
        self.combo = combo if ok else ""
        return ok

    def unregister(self):
        if self.combo:
            user32.UnregisterHotKey(None, self.ID)
            self.combo = ""
