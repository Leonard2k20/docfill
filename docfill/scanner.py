"""Scan directly from a scanner – no Windows Scan or printer app needed.

Uses WIA (Windows Image Acquisition), the scanner interface built into Windows that the
Windows Scan app uses too. Every scanner or all-in-one printer whose driver is installed
appears here. Windows only; on other systems the feature reports itself unavailable.
"""
from __future__ import annotations

import io
import sys
import threading
from typing import Any, Callable

from PIL import Image

from . import config

# WIA property ids
INTENT, XRES, YRES, XPOS, YPOS, XEXT, YEXT = 6146, 6147, 6148, 6149, 6150, 6151, 6152
INTENT_COLOR, INTENT_GRAY = 1, 2
SCANNER_TYPE = 1
FMT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
FMT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"
FMT_JPEG = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"

_ERRORS = {
    0x80210002: "Paper jam in the scanner.",
    0x80210003: "The document feeder is empty – put the page on the glass or into the feeder.",
    0x80210005: "The scanner is offline. Switch it on and check the cable or Wi-Fi connection.",
    0x80210006: "The scanner is busy. Wait a moment and try again.",
    0x8021000A: "The connection to the scanner failed. Check the cable or Wi-Fi and try again.",
    0x80210015: "No scanner found. Switch it on and check that it is connected to this computer.",
    0x80210016: "The scanner cover is open.",
    0x80210017: "The scanner lamp is off or warming up. Try again in a moment.",
    0x80070015: "The scanner is not ready. Switch it on and try again.",
}

_lock = threading.Lock()


class ScanError(RuntimeError):
    pass


def _com() -> tuple[Any, Any]:
    """(win32com.client, pythoncom) or raise ScanError."""
    if not sys.platform.startswith("win"):
        raise ScanError("Scanning from DocFill works on Windows only.")
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise ScanError("The scanner component is missing – run install.bat again.") from exc
    return win32com.client, pythoncom


def _friendly(exc: Exception) -> str:
    codes = []
    for a in getattr(exc, "args", ()):
        if isinstance(a, int):
            codes.append(a & 0xFFFFFFFF)
        elif isinstance(a, tuple):
            codes += [x & 0xFFFFFFFF for x in a if isinstance(x, int)]
    hr = getattr(exc, "hresult", None)
    if isinstance(hr, int):
        codes.insert(0, hr & 0xFFFFFFFF)
    for c in codes:
        if c in _ERRORS:
            return _ERRORS[c]
    return f"The scanner reported an error ({exc}). Check that it is switched on, or scan with the printer's app."


def _device_manager(factory: Callable[[], Any] | None = None) -> Any:
    if factory:
        return factory()
    client, _ = _com()
    return client.Dispatch("WIA.DeviceManager")


def list_scanners(factory: Callable[[], Any] | None = None) -> list[dict[str, str]]:
    """Scanners known to Windows: [{id, name}]."""
    com = None if factory else _com()[1]
    if com:
        com.CoInitialize()
    try:
        dm = _device_manager(factory)
        out = []
        for i in range(1, dm.DeviceInfos.Count + 1):
            info = dm.DeviceInfos.Item(i)
            if info.Type != SCANNER_TYPE:
                continue
            try:
                name = str(info.Properties("Name").Value)
            except Exception:  # noqa: BLE001
                name = "Scanner"
            out.append({"id": str(info.DeviceID), "name": name})
        return out
    except ScanError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ScanError(_friendly(exc)) from exc
    finally:
        if com:
            com.CoUninitialize()


def _set(item: Any, pid: int, value: Any) -> None:
    try:
        item.Properties(str(pid)).Value = value
    except Exception:  # noqa: BLE001 - some drivers do not offer every property
        pass


def _max(item: Any, pid: int) -> int | None:
    try:
        return int(item.Properties(str(pid)).SubTypeMax)
    except Exception:  # noqa: BLE001
        return None


def scan(scanner_id: str = "", paper_mm: tuple[float, float] = (210.0, 297.0), dpi: int = 300,
         color: bool = True, factory: Callable[[], Any] | None = None) -> bytes:
    """Scan one page from the glass, exactly the paper size from the corner with the arrow.
    Returns a JPEG with the resolution stored, so the page size is known exactly."""
    dpi = int(max(150, min(600, dpi)))
    com = None if factory else _com()[1]
    if not _lock.acquire(timeout=1):
        raise ScanError("A scan is already running.")
    try:
        if com:
            com.CoInitialize()
        dm = _device_manager(factory)
        info = None
        for i in range(1, dm.DeviceInfos.Count + 1):
            cand = dm.DeviceInfos.Item(i)
            if cand.Type == SCANNER_TYPE and (not scanner_id or str(cand.DeviceID) == scanner_id):
                info = cand
                break
        if info is None:
            raise ScanError(_ERRORS[0x80210015])
        device = info.Connect()
        item = device.Items.Item(1)
        # Order matters: the intent resets resolution and area on many drivers.
        _set(item, INTENT, INTENT_COLOR if color else INTENT_GRAY)
        _set(item, XRES, dpi)
        _set(item, YRES, dpi)
        _set(item, XPOS, 0)
        _set(item, YPOS, 0)
        w_px = int(round(paper_mm[0] / config.MM_PER_INCH * dpi))
        h_px = int(round(paper_mm[1] / config.MM_PER_INCH * dpi))
        mx, my = _max(item, XEXT), _max(item, YEXT)
        _set(item, XEXT, min(w_px, mx) if mx else w_px)
        _set(item, YEXT, min(h_px, my) if my else h_px)
        image = None
        last: Exception | None = None
        for fmt in (FMT_PNG, FMT_BMP, FMT_JPEG):
            try:
                image = item.Transfer(fmt)
                break
            except Exception as exc:  # noqa: BLE001 - format not supported by this driver
                last = exc
        if image is None:
            raise ScanError(_friendly(last or Exception("no image")))
        raw = bytes(image.FileData.BinaryData)
        with Image.open(io.BytesIO(raw)) as im:
            out = io.BytesIO()
            im.convert("RGB").save(out, "JPEG", quality=95, subsampling=0, dpi=(dpi, dpi))
        return out.getvalue()
    except ScanError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ScanError(_friendly(exc)) from exc
    finally:
        if com:
            com.CoUninitialize()
        _lock.release()


def status() -> dict[str, Any]:
    """For the user interface: is scanning possible here, and which scanners exist."""
    try:
        scanners = list_scanners()
        return {"supported": True, "scanners": scanners,
                "message": "" if scanners else "No scanner found. Switch it on and check that it is connected."}
    except ScanError as exc:
        supported = sys.platform.startswith("win")
        return {"supported": supported, "scanners": [], "message": str(exc)}
