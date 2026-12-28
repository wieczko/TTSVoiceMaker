#!/usr/bin/env python3
"""Launch TTS Voice Maker in a native desktop window."""

from __future__ import annotations

import threading

import webview

from app import HOST, RequestHandler, ThreadingHTTPServer


def main() -> None:
    # Bind an ephemeral port to avoid collisions with another local app instance.
    server = ThreadingHTTPServer((HOST, 0), RequestHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    url = f"http://{HOST}:{server.server_port}"

    try:
        webview.create_window(
            "TTS Voice Maker",
            url,
            width=960,
            height=820,
            min_size=(540, 640),
        )
        webview.start()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
