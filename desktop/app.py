"""Entry point for the packaged Mac app.

Starts the existing FastAPI backend (api/main.py) in a background thread and
shows it in a native window via pywebview. This file is only used by the
frozen Mac app (see desktop/meridian.spec) -- normal development still uses
`uvicorn api.main:app --reload` directly and never imports this module.
"""

from __future__ import annotations

import socket
import threading
import time

import uvicorn
import webview

from api.main import app as fastapi_app


def _free_port() -> int:
    """Pick an unused local port so the packaged app never collides with a
    dev server (or another copy of itself) already running on 8000."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run_server(port: int) -> None:
    # Pure-Python loop/http implementations: avoids bundling uvloop/httptools
    # (C extensions with their own PyInstaller quirks) for no real benefit on
    # a single-user loopback server.
    config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        loop="asyncio",
        http="h11",
        ws="none",
    )
    uvicorn.Server(config).run()


def _wait_until_ready(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Meridian's local server did not start in time")


def main() -> None:
    port = _free_port()
    threading.Thread(target=_run_server, args=(port,), daemon=True).start()
    _wait_until_ready(port)

    webview.create_window(
        "Meridian",
        f"http://127.0.0.1:{port}/",
        width=1280,
        height=840,
        min_size=(900, 600),
    )
    webview.start()


if __name__ == "__main__":
    main()
