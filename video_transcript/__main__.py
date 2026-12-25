"""Starts the app and opens its page: python -m video_transcript"""

import os
import shutil
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from . import dialog
from .drive import Drive
from .engine import Engine
from .server import MARK, create, show_folder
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


def has_screen() -> bool:
    """A Linux server has none. Its page is opened on another computer."""
    if sys.platform != "linux":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("xdg-open") is not None


def welcome(port: int, screen: bool, public: bool) -> str:
    address = f"http://127.0.0.1:{port}"
    if public:
        return "\n  Transkrip Video/Audio sudah berjalan.\n"
    if screen:
        return f"\n  Transkrip Video/Audio terbuka di {address}\n  Biarkan jendela ini terbuka selama transkrip berjalan.\n"
    return (
        "\n  Transkrip Video/Audio sudah berjalan. Server ini tidak punya layar, jadi buka dari komputer lain:\n\n"
        f"    1. Jalankan di komputer itu: ssh -L {port}:127.0.0.1:{port} <user>@<alamat server>\n"
        f"    2. Buka {address} di browser-nya.\n\n"
        "  Biarkan terminal ini terbuka selama transkrip berjalan.\n"
    )


def main() -> None:
    key, mounted = os.environ.get("VIDEO_TRANSCRIPT_KEY", ""), os.environ.get("VIDEO_TRANSCRIPT_DRIVE")
    screen = has_screen() and not key
    port = next((p for p in PORTS if not free(p) and ours(p)), None)
    if port:
        if screen:
            print("Transkrip Video/Audio sudah berjalan, jadi halamannya saja yang dibuka.")
            webbrowser.open(f"http://127.0.0.1:{port}")
        else:
            print(welcome(port, screen, bool(key)))
        return
    port = next((p for p in PORTS if free(p)), None)
    if port is None:
        raise SystemExit("Port 8420 sampai 8429 sedang dipakai program lain.")
    home = Path(os.environ.get("VIDEO_TRANSCRIPT_HOME", Path(__file__).parents[1]))
    # The models are large, so they can be somewhere else than the results.
    engine = Engine(Path(os.environ.get("VIDEO_TRANSCRIPT_MODELS", home / "data")))
    work = Work(home, engine, Drive(home / "data"))
    # On Linux the page shows the folders itself, also where there is a screen: windows are not the same on every one.
    ask = None if sys.platform == "linux" else dialog.ask
    app = create(work, port, ask, show_folder if screen else None, key, Path(mounted) if mounted else None)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))

    def opened():
        print(welcome(port, screen, bool(key)), flush=True)
        if screen and os.environ.get("VIDEO_TRANSCRIPT_BROWSER") != "0":
            webbrowser.open(f"http://127.0.0.1:{port}")

    work.start()
    threading.Timer(1, opened).start()
    try:
        server.run()
    finally:
        # Without waiting for the video that is worked on: the list is saved, and files are only ever written whole.
        os._exit(0)


if __name__ == "__main__":
    main()
