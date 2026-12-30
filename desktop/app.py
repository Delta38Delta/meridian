"""Entry point for the packaged Mac app.

Starts the existing FastAPI backend (api/main.py) in a background thread and
shows it in a native window via pywebview. This file is only used by the
frozen Mac app (see desktop/meridian.spec) -- normal development still uses
`uvicorn api.main:app --reload` directly and never imports this module.
"""

from __future__ import annotations

import shutil
import socket
import threading
import time

import uvicorn
import webview

from api.main import TEMPLATE_PATH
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


class Api:
    """JS-callable bridge for packaged-app-only affordances (frontend/app.js
    showReport()). pywebview's WKWebView backend does not support <a
    download> the way a real browser does -- clicking it navigates the
    whole window to the blob: URL instead of downloading, which looks
    like a crash and leaves no way back to the app. These two methods are
    the native-window replacement: a report opens in its own window
    rather than replacing the main one, and "save" uses a real macOS
    Save panel instead of a browser download."""

    def show_report(self, title: str, html: str) -> None:
        # Same Api instance (js_api=self), so the report window's own
        # "Save as .txt" button can call save_text() too.
        #
        # A window created (via this js_api callback) *after* webview.start()
        # has already run sometimes paints blank on macOS if given its real
        # content directly in create_window(html=...) -- a known pywebview/
        # WKWebView timing quirk. Giving it empty content up front and
        # loading the real html once the window's `loaded` event fires
        # reliably avoids it. The handler must detach itself first: load_html
        # fires `loaded` again, so otherwise the window reloads forever and
        # can't be scrolled, printed or saved from.
        window = webview.create_window(
            title, html="", width=1040, height=800, min_size=(480, 360), js_api=self
        )

        def load_once() -> None:
            window.events.loaded -= load_once
            window.load_html(html)

        window.events.loaded += load_once

    def save_text(self, suggested_name: str, text: str) -> bool:
        window = webview.windows[-1]
        result = window.create_file_dialog(webview.FileDialog.SAVE, save_filename=suggested_name)
        if not result:
            return False
        path = result if isinstance(result, str) else result[0]
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return True

    def save_template(self) -> bool:
        result = webview.windows[0].create_file_dialog(
            webview.FileDialog.SAVE, save_filename=TEMPLATE_PATH.name
        )
        if not result:
            return False
        shutil.copyfile(TEMPLATE_PATH, result if isinstance(result, str) else result[0])
        return True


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
        js_api=Api(),
    )
    webview.start()


if __name__ == "__main__":
    main()
