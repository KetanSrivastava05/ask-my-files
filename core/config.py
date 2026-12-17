"""Where things live, and the user's settings (a small JSON file)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

APP_NAME = "Ask My Files"
APP_ID = "AskMyFiles"


def data_dir() -> Path:
    """%LOCALAPPDATA%\\ask_my_files - outside OneDrive, never synced anywhere.

    ASK_MY_FILES_HOME overrides it (used by the tests to keep a throw-away index).
    """
    override = os.environ.get("ASK_MY_FILES_HOME")
    base = Path(override) if override else Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ask_my_files"
    base.mkdir(parents=True, exist_ok=True)
    return base


def db_path() -> Path:
    return data_dir() / "index.sqlite3"


def models_dir() -> Path:
    # The embedding model is shared by every index, so the tests can reuse the real download.
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ask_my_files" / "models"


def default_folders() -> list[str]:
    home = Path.home()
    out = []
    for name in ("Downloads", "Documents", "Desktop", "Pictures"):
        p = _known_folder(name) or home / name
        if p.exists():
            out.append(str(p))
    return out


def _known_folder(name: str) -> Path | None:
    """Real location of Documents/Desktop/Pictures (OneDrive often moves them)."""
    guids = {
        "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
        "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
        "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
        "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    }
    try:
        import ctypes
        from ctypes import wintypes
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(guids[name])
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            p = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return p
    except Exception:
        pass
    return None


DEFAULTS = {
    "folders": None,          # None = default_folders()
    "paused": False,
    "ocr_images": True,
    "hotkey": "Ctrl+Alt+Space",
}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "settings.json"
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        if not self.data.get("folders"):
            self.data["folders"] = default_folders()

    def get(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key, value):
        with self._lock:
            self.data[key] = value
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
