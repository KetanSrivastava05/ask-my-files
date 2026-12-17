"""Text recognition with the OCR engine built into Windows 10/11 - offline, nothing to install.

One PowerShell process handles a whole batch of images (starting PowerShell and
loading WinRT costs about a second, so per-image processes would be slow).
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

NO_WINDOW = 0x08000000
MARK = "@@ASKMYFILES-OCR@@"

_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) {
    $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $null = $task.Wait(-1); $task.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($engine -eq $null) { throw 'No OCR language installed' }
foreach ($path in [System.IO.File]::ReadAllLines($args[0])) {
    "MARKER $path"
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach ($line in $result.Lines) { $line.Text }
        $stream.Dispose()
    } catch { }
}
""".replace("MARKER", MARK)


def _prepare(img, out: Path):
    """Save a PIL image as a PNG sized the way Windows OCR likes (about 1000-4000 px)."""
    from PIL import Image
    img = img.convert("RGB")
    w, h = img.size
    if max(w, h) > 4000:
        s = 4000 / max(w, h)
        img = img.resize((int(w * s), int(h * s)), Image.LANCZOS)
    elif max(w, h) < 800:
        s = 1600 / max(w, h)
        img = img.resize((int(w * s), int(h * s)), Image.LANCZOS)
    img.save(out)


def ocr_images(images: list, timeout: float = 600) -> list[str]:
    """OCR a list of PIL images in one PowerShell run. Returns one text per image ('' on failure)."""
    if not images:
        return []
    with tempfile.TemporaryDirectory(prefix="amf_ocr_") as td:
        td = Path(td)
        paths = []
        for i, img in enumerate(images):
            p = td / f"{i}.png"
            try:
                _prepare(img, p)
            except Exception:
                pass
            paths.append(str(p))
        (td / "list.txt").write_text("\n".join(paths), encoding="utf-8")
        script = td / "ocr.ps1"
        script.write_text(_PS, encoding="utf-8-sig")
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(script), str(td / "list.txt")],
                capture_output=True, creationflags=NO_WINDOW, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError):
            return [""] * len(images)
    out: dict[str, list[str]] = {}
    cur = None
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith(MARK):
            cur = line[len(MARK):].strip()
            out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return ["\n".join(out.get(p, [])).strip() for p in paths]
