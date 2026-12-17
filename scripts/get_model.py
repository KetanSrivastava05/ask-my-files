"""One-time download of the small offline embedding model (used by setup.bat).

Run with the CA bundle from win_ca_bundle.py in REQUESTS_CA_BUNDLE / SSL_CERT_FILE so
certificate checks stay on even behind HTTPS-scanning antivirus.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import embed  # noqa: E402
from core.config import models_dir  # noqa: E402

print(f"Downloading {embed.MODEL} to {models_dir()} ...")
embed.download()
print("Model ready.")
