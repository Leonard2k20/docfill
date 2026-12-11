"""Updates from GitHub Releases.

The person who manages DocFill publishes a new installer (DocFill-x.y.z-Setup.exe) as a release
in a public GitHub repository, e.g.  github.com/<user>/docfill-updates . Every installed DocFill
asks GitHub for the latest release, offers it, downloads it, checks it and installs it silently;
DocFill then starts again by itself. Only the version number is asked – no data leaves the PC.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import config

API = os.environ.get("DOCFILL_UPDATE_API", "https://api.github.com").rstrip("/")
_TEST_API = "DOCFILL_UPDATE_API" in os.environ
REPO_FILE = config.PACKAGE_DIR / "update_repo.txt"

STATE: dict[str, Any] = {"phase": "idle", "done": 0, "total": 0, "error": "", "file": "", "release": None}
_lock = threading.Lock()


class UpdateError(RuntimeError):
    pass


def repo() -> str:
    """'owner/name' of the repository with the releases ('' = updates not set up)."""
    val = os.environ.get("DOCFILL_UPDATE_REPO", "")
    if not val and REPO_FILE.exists():
        val = REPO_FILE.read_text(encoding="utf-8-sig").strip()
    val = val.strip().strip("/")
    val = re.sub(r"^https?://github\.com/", "", val)
    return val if re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", val) else ""


def parse_version(text: str) -> tuple[int, int, int]:
    nums = [int(n) for n in re.findall(r"\d+", text or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))  # type: ignore[return-value]


def installed_app() -> bool:
    """True for DocFill installed with the Setup (only that one can replace itself)."""
    if not (getattr(sys, "frozen", False) and sys.platform.startswith("win")):
        return False
    return any(Path(sys.executable).parent.glob("unins*.exe"))


def _get(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"DocFill/{config.VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (https / test URL only)


def check(timeout: float = 8) -> dict[str, Any]:
    """Ask for the latest release. Never raises – the answer carries a message instead."""
    base = {"current": config.VERSION, "repo": repo(), "can_install": installed_app()}
    if not base["repo"]:
        return {**base, "configured": False, "available": False,
                "message": "Updates are not set up in this copy of DocFill."}
    try:
        with _get(f"{API}/repos/{base['repo']}/releases/latest", timeout) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        msg = ("No update has been published yet." if exc.code == 404 else
               "GitHub is busy right now – DocFill looks again later." if exc.code in (403, 429) else
               f"Could not check for updates (GitHub answered {exc.code}).")
        return {**base, "configured": True, "available": False, "message": msg}
    except Exception:  # noqa: BLE001
        return {**base, "configured": True, "available": False,
                "message": "Could not check for updates – no internet connection?"}
    asset = next((a for a in rel.get("assets", []) if str(a.get("name", "")).lower().endswith("-setup.exe")), None)
    latest = str(rel.get("tag_name") or rel.get("name") or "").lstrip("vV")
    newer = parse_version(latest) > parse_version(config.VERSION)
    info = {**base, "configured": True, "latest": latest, "available": bool(newer and asset),
            "notes": str(rel.get("body") or "")[:4000], "page": rel.get("html_url") or "",
            "size": int(asset.get("size") or 0) if asset else 0,
            "message": "" if newer else "DocFill is up to date."}
    if newer and not asset:
        info["message"] = f"Version {latest} is published, but without a …-Setup.exe file."
    if info["available"]:
        with _lock:
            STATE["release"] = {"version": latest, "url": asset.get("browser_download_url", ""),
                                "size": info["size"], "digest": str(asset.get("digest") or ""),
                                "name": str(asset.get("name"))}
    return info


def _download(rel: dict[str, Any]) -> None:
    try:
        url = rel["url"]
        if not (url.startswith("https://") or _TEST_API):
            raise UpdateError("Refused a download address that is not secure.")
        folder = Path(tempfile.gettempdir()) / "DocFill-update"
        folder.mkdir(exist_ok=True)
        target = folder / re.sub(r"[^A-Za-z0-9._-]", "_", rel["name"])
        sha = hashlib.sha256()
        with _get(url, 30) as r, open(target, "wb") as out:
            total = int(r.headers.get("Content-Length") or rel["size"] or 0)
            STATE.update(total=total, done=0)
            while chunk := r.read(256 * 1024):
                out.write(chunk)
                sha.update(chunk)
                STATE["done"] += len(chunk)
        if rel["size"] and target.stat().st_size != rel["size"]:
            raise UpdateError("The download is incomplete – please try again.")
        if rel["digest"].startswith("sha256:") and sha.hexdigest() != rel["digest"][7:].lower():
            raise UpdateError("The downloaded file is damaged (checksum differs) – please try again.")
        STATE.update(phase="ready", file=str(target))
    except Exception as exc:  # noqa: BLE001
        msg = str(exc) if isinstance(exc, UpdateError) else "The download failed – check the internet connection."
        STATE.update(phase="error", error=msg)


def start_download() -> dict[str, Any]:
    with _lock:
        rel = STATE.get("release")
        if not rel:
            raise UpdateError("Check for updates first.")
        if STATE["phase"] == "downloading":
            return status()
        STATE.update(phase="downloading", done=0, total=rel["size"], error="", file="")
    threading.Thread(target=_download, args=(rel,), daemon=True).start()
    return status()


def status() -> dict[str, Any]:
    rel = STATE.get("release") or {}
    return {k: STATE[k] for k in ("phase", "done", "total", "error")} | {"version": rel.get("version", "")}


def backup_register() -> Path | None:
    """Copy the register before an update (kept in <data>/backups, last 5)."""
    src = config.DATA_DIR / "register.db"
    if not src.exists():
        return None
    folder = config.DATA_DIR / "backups"
    folder.mkdir(exist_ok=True)
    dst = folder / f"register-before-update-{config.VERSION}-{time.strftime('%Y%m%d-%H%M%S')}.db"
    shutil.copy2(src, dst)
    for old in sorted(folder.glob("register-before-update-*.db"))[:-5]:
        old.unlink(missing_ok=True)
    return dst


def install(launch: Callable[[list[str]], None] | None = None,
            quit_app: Callable[[], None] | None = None) -> dict[str, Any]:
    """Run the downloaded Setup silently and quit, so it can replace DocFill. The Setup
    starts DocFill again when it is done."""
    if STATE["phase"] != "ready" or not Path(STATE["file"]).exists():
        raise UpdateError("The update is not downloaded yet.")
    if launch is None and not installed_app():
        raise UpdateError("Only the installed DocFill can update itself. Install the new Setup by hand.")
    backup_register()
    args = [STATE["file"], "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/CLOSEAPPLICATIONS"]
    (launch or _launch_detached)(args)
    STATE["phase"] = "installing"
    threading.Timer(1.5, quit_app or (lambda: os._exit(0))).start()
    return status()


def _launch_detached(args: list[str]) -> None:
    # wait ~3 s so this DocFill has quit and its files can be replaced, then run the Setup
    # One plain command line: passing a list would let Python re-quote it ("\"\""), which cmd
    # cannot read ("Windows cannot find '\\'" in 1.4.0). cmd keeps the quotes around the Setup
    # path because the line after /c does not start with a quote.
    flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
    subprocess.Popen(_detached_command(args), creationflags=flags, close_fds=True)  # noqa: S603


def _detached_command(args: list[str]) -> str:
    return "cmd /c ping -n 4 127.0.0.1 >nul & " + subprocess.list2cmdline(args)
