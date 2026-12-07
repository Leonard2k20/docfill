"""Start DocFill:  python -m docfill  [--port 8765] [--no-browser] [--exit-when-closed]

As a packaged Windows app (DocFill.exe) it runs without a console window, opens its
own window, reuses an already running DocFill, and quits when the window is closed."""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import config

FROZEN = getattr(sys, "frozen", False)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):
            # Ignore sockets of a just-closed DocFill in TIME_WAIT (uvicorn does the same).
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _running_docfill(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return json.loads(r.read()).get("app") == config.APP_NAME
    except Exception:  # noqa: BLE001
        return False


def _free_port(preferred: int) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 30)):
        if _port_free(port):
            return port
    raise SystemExit("No free port found.")


def _open_window(url: str) -> None:
    """Open the editor. On Windows, Microsoft Edge in app mode looks like a desktop window."""
    if sys.platform.startswith("win"):
        for exe in (shutil.which("msedge"),
                    os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                    os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")):
            if exe and os.path.isfile(exe):
                try:
                    subprocess.Popen([exe, f"--app={url}", "--window-size=1500,950"])
                    return
                except OSError:
                    pass
    webbrowser.open(url)


def _watch_window(server) -> None:  # noqa: ANN001 - uvicorn.Server
    """Stop when the window was closed (goodbye signal or no sign of life for 5 minutes)."""
    from .server import LAST_PING
    start = time.time()
    while not server.should_exit:
        time.sleep(5)
        now = time.time()
        if LAST_PING["bye"] and now - LAST_PING["bye"] > 20 and LAST_PING["bye"] >= LAST_PING["t"]:
            server.should_exit = True
        elif LAST_PING["t"] and now - LAST_PING["t"] > 300:
            server.should_exit = True
        elif not LAST_PING["t"] and now - start > 180:
            server.should_exit = True  # window never opened


def main() -> None:
    ap = argparse.ArgumentParser(prog="docfill", description="DocFill – scan forms and fill them in digitally.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open a window")
    ap.add_argument("--exit-when-closed", action="store_true", help="quit when the window is closed")
    args = ap.parse_args()
    exit_when_closed = args.exit_when_closed or (FROZEN and not args.no_browser)

    config.ensure_dirs()
    if FROZEN:
        # No console in the app: keep a log file for support.
        logging.basicConfig(filename=str(config.DATA_DIR / "docfill.log"), level=logging.WARNING,
                            format="%(asctime)s %(levelname)s %(message)s")
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")  # noqa: SIM115
        if sys.stderr is None:
            sys.stderr = open(config.DATA_DIR / "docfill.log", "a", encoding="utf-8")  # noqa: SIM115

    # Already running? Just open another window.
    if not args.no_browser and not _port_free(args.port) and _running_docfill(args.port):
        _open_window(f"http://127.0.0.1:{args.port}/")
        return

    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"{config.APP_NAME} {config.VERSION}")
    print(f"Data folder : {config.DATA_DIR}")
    print(f"Running at  : {url}   (close this window to stop DocFill)")

    from .fonts import registry
    threading.Thread(target=registry.load, daemon=True).start()

    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(1.2), _open_window(url)), daemon=True).start()

    import uvicorn
    from .server import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           log_config=None if FROZEN else uvicorn.config.LOGGING_CONFIG))
    if exit_when_closed:
        threading.Thread(target=_watch_window, args=(server,), daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
