"""What is kept, all inside the app's own folder:

hasil/<picked folder>/<video>.txt, .srt and .vtt   for people
data/daftar.json                                   the list of videos and the settings
data/transkrip/<id>.json                           the transcripts again, for the page
data/model/, data/unduhan/                         Whisper, and videos from Google Drive while they are worked on
"""

import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import BinaryIO

from .exports import FORMATS, export


def write(path: Path, text: str) -> None:
    """Writes a file in one step, so a power cut never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8", newline="\n")
    for wait in (0.1, 0.5, 2, None):
        try:
            os.replace(part, path)
            return
        except PermissionError:  # a virus scanner or an open editor holds the old file for a moment
            if wait is None:
                raise
            time.sleep(wait)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.IGNORECASE)


def file_name(name: str) -> str:
    """A name Windows takes, short enough to stay below its limit for a whole path."""
    name = re.sub(r"[\\/|:]", "-", name)
    name = " ".join(re.sub(r'[*?"<>\x00-\x1f]', "", name).split())[:100].strip(" .")
    return f"_{name}" if not name or RESERVED.match(name) else name


class Store:
    def __init__(self, home: Path):
        self.results, self.data = home / "hasil", home / "data"
        self.data.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict:
        return read_json(self.data / "daftar.json", {})

    def save(self, state: dict) -> None:
        write(self.data / "daftar.json", json.dumps(state, ensure_ascii=False))

    def free(self, folder: str, name: str, taken: set[str]) -> str:
        """Where the files of a video go, without ever writing over what is there already."""
        base = "/".join([*(file_name(part) for part in folder.split("/") if part), file_name(name)])
        place, number = base, 1
        while place.lower() in taken or any((self.results / f"{place}.{kind}").exists() for kind in FORMATS):
            number += 1
            place = f"{base} ({number})"
        return place

    def write(self, item: dict, transcript: dict) -> None:
        for kind in FORMATS:
            write(self.results / f"{item['out']}.{kind}", export(kind, transcript["rows"]))
        write(self.data / "transkrip" / f"{item['id']}.json", json.dumps(transcript, ensure_ascii=False))

    def pack(self, file: BinaryIO) -> None:
        """All results as one ZIP file."""
        with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as pack:
            for path in sorted(self.results.rglob("*")):
                if path.suffix[1:] in FORMATS:
                    pack.write(path, path.relative_to(self.results))

    def read(self, item_id: str) -> dict:
        found = read_json(self.data / "transkrip" / f"{item_id}.json", None)
        if found is None:
            raise KeyError(item_id)
        return found
