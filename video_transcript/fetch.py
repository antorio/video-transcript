"""Downloads a large file, going on where it stopped when the connection drops."""

import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from . import Halt

TRIES = 8  # in a row without a single new byte; the waits between them add up to about four minutes
SPARE = 1 << 30  # bytes that stay free on the disk


def download(
    url: str,
    path: Path,
    size: int,
    progress: Callable[[int, int], None] = lambda done, total: None,
    headers: Callable[[], dict] = dict,
    client: httpx.Client | None = None,
    wait: Callable[[float], None] = time.sleep,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(path.parent).free < size - have + SPARE:
        raise Halt(f"Disk hampir penuh. Kosongkan sekitar {(size - have + SPARE) / 1e9:.0f} GB, lalu klik Resume.")
    client = client or httpx.Client(follow_redirects=True, timeout=30)
    tries = 0
    while have < size:
        before = have
        try:
            ask = {**headers(), **({"Range": f"bytes={have}-"} if have else {})}
            with client.stream("GET", url, headers=ask) as answer:
                answer.raise_for_status()
                if have and answer.status_code != 206:
                    have = 0  # the server starts from the beginning
                with part.open("ab" if have else "wb") as file:
                    for chunk in answer.iter_bytes():
                        file.write(chunk)
                        have += len(chunk)
                        progress(have, size)
        except httpx.HTTPStatusError as error:
            if error.response.status_code < 500 and error.response.status_code != 429:
                raise
        except httpx.TransportError:
            pass
        if have < size:
            tries = 0 if have > before else tries + 1
            if tries >= TRIES:
                raise Halt("Internet terputus. Klik Resume kalau sudah tersambung lagi.")
            wait(min(2**tries, 60))
    os.replace(part, path)
