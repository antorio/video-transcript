"""Starts the app and opens its page: python -m video_transcript"""

import os
import socket
import threading
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from .drive import Drive
from .engine import Engine
from .server import MARK, create
from .work import Work

PORTS = range(8420, 8430)


def ours(port: int) -> bool:
    """Whether the app is already running here."""
    try:
        return MARK in httpx.get(f"http://127.0.0.1:{port}/api/state", timeout=3).headers
    except httpx.HTTPError:
        return False


def free(port: int) -> bool:
    with socket.socket() as probe:
        if os.name != "nt":
            # Or a port stays taken for a minute after the app was closed. On Windows this would mean something else.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def main() -> None:
    port = next((p for p in PORTS if not free(p) and ours(p)), None)
    if port:
        print("Transkrip Video sudah berjalan, jadi halamannya saja yang dibuka.")
        webbrowser.open(f"http://127.0.0.1:{port}")
        return
    port = next((p for p in PORTS if free(p)), None)
    if port is None:
        raise SystemExit("Port 8420 sampai 8429 sedang dipakai program lain.")
    home = Path(os.environ.get("VIDEO_TRANSCRIPT_HOME", Path(__file__).parents[1]))
    work = Work(home, Engine(home / "data"), Drive(home / "data"))
    server = uvicorn.Server(uvicorn.Config(create(work, port), host="127.0.0.1", port=port, log_level="warning"))

    def opened():
        address = f"http://127.0.0.1:{port}"
        print(
            f"\n  Transkrip Video terbuka di {address}\n  Biarkan jendela ini terbuka selama transkrip berjalan.\n", flush=True
        )
        if os.environ.get("VIDEO_TRANSCRIPT_BROWSER") != "0":
            webbrowser.open(address)

    work.start()
    threading.Timer(1, opened).start()
    try:
        server.run()
    finally:
        # Without waiting for the video that is worked on: the list is saved, and files are only ever written whole.
        os._exit(0)


if __name__ == "__main__":
    main()
