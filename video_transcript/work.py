"""The list of videos: they are transcribed one after another, while the next one is being made ready.

The list is saved. After the app was closed or the computer restarted, it goes on with whatever is not done yet, and
starts the video it was in the middle of again.
"""

import contextlib
import ctypes
import hashlib
import os
import re
import sys
import threading
import time
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from . import SAMPLE_RATE, Halt, Problem, audio, speech
from .engine import MODELS, TEMPERATURES, Engine, is_out_of_memory
from .store import Store

AHEAD = 2  # videos that are made ready, the one being transcribed included
LANGUAGES = ("id", "en", "ar", "jw", "su", "auto")
HINT = 300  # characters; more would leave the model too little room for the transcript


class Cancelled(Exception):
    pass


def natural(path: Path | str) -> list:
    """Sorts "Bagian 2" before "Bagian 10"."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", str(path).lower()) if p]


def scan(folder: Path) -> list[Path]:
    """Every video and sound file below a folder."""
    found = []
    for place, folders, files in os.walk(folder):
        folders[:] = [f for f in folders if not f.startswith((".", "$"))]
        found += [Path(place, f) for f in files if Path(f).suffix.lower() in audio.KINDS and not f.startswith("._")]
    return sorted(found, key=natural)


def look(folder: Path) -> dict:
    """What is right inside a folder, to choose from on the page, and the way there from the top."""
    folders, videos = [], []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                about = {"id": entry.path, "name": entry.name}
                if entry.name.startswith((".", "$")):
                    continue
                with contextlib.suppress(OSError):  # a link to nowhere
                    if entry.is_dir():
                        folders.append(about)
                    elif Path(entry.name).suffix.lower() in audio.KINDS:
                        videos.append({**about, "size": entry.stat().st_size})
    except PermissionError:
        raise Problem("Folder ini tidak boleh dibuka oleh akun ini.") from None
    except OSError:
        raise Problem("Folder ini tidak ada lagi.") from None
    for found in (folders, videos):
        found.sort(key=lambda entry: natural(entry["name"]))
    way = [*reversed(folder.parents), folder][1:]
    return {"folders": folders, "videos": videos, "place": [{"id": str(p), "name": p.name} for p in way]}


def stay_awake(on: bool) -> None:
    """Keeps Windows from going to sleep while there is work. The screen may still turn off."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (1 if on else 0))


class Work:
    def __init__(self, home: Path, engine: Engine, drive, find_speech=speech.find):
        self.store, self.engine, self.drive, self.find_speech = Store(home), engine, drive, find_speech
        saved = self.store.load()
        self.items: dict[str, dict] = {item["id"]: item for item in saved.get("items", [])}
        self.settings = {"language": "id", "hint": "", "model": None, **saved.get("settings", {})}
        self.running, self.reason = saved.get("running", False), None
        self.paused = False  # started before, so the page says "Resume", also between two videos
        self.version = 1  # goes up when the list changes, so the page only asks for it then
        self.step: dict = {}  # what is happening to the video that is worked on
        self.current: str | None = None
        self.retry_gpu = False
        self.heard, self.spent = 0, 0.0  # bytes done and seconds they took, for the time that is left
        self.changed = threading.Condition(threading.RLock())
        self.saving = threading.Lock()
        self.ready: dict[str, Future] = {}
        self.preparing = ThreadPoolExecutor(1, thread_name_prefix="prepare")
        for left in (self.store.data / "unduhan").glob("*"):
            if left.stem.split(".")[0] not in self.items:
                left.unlink()

    def start(self) -> None:
        threading.Thread(target=self.run, daemon=True, name="work").start()

    # Reading

    def waiting(self) -> list[dict]:
        return [item for item in self.items.values() if item["state"] == "waiting"]

    def model(self) -> str:
        return self.settings["model"] or self.engine.default()

    def state(self) -> dict:
        with self.changed:
            left = sum(item["size"] for item in self.waiting())
            step = dict(self.step)
            if self.current in self.items and step.get("total") and step["step"] == "text":
                left -= self.items[self.current]["size"] * step["done"] / step["total"]
            device = self.engine.device
            return {
                "version": self.version,
                "running": self.running,
                "paused": self.paused,
                "reason": self.reason,
                "current": self.current if self.running or step else None,
                "step": step,
                "timeLeft": round(left * self.spent / self.heard) if self.heard else None,
                "device": device and {"kind": device.kind, "name": device.name, "memory": device.memory, "note": device.note},
                "settings": {**self.settings, "model": self.model()},
                "drive": self.drive.state(),
            }

    def item(self, item_id: str) -> dict:
        with self.changed:
            return dict(self.items[item_id])

    def listed(self) -> dict:
        with self.changed:
            keys = ("id", "name", "folder", "state", "error", "seconds")
            return {"version": self.version, "items": [{k: item.get(k) for k in keys} for item in self.items.values()]}

    # Changing

    def add(self, new: list[dict]) -> dict:
        """Puts videos at the end of the list. Those that are on it already stay as they are."""
        with self.changed:
            self.paused = self.paused and bool(self.waiting())
            taken = {item["out"].lower() for item in self.items.values()}
            added = 0
            for item in new:
                key = "|".join(str(item[k]) for k in ("from", "path", "size", "changed"))
                item["id"] = hashlib.sha1(key.encode()).hexdigest()[:16]
                if item["id"] in self.items:
                    continue
                item["out"] = self.store.free(item["folder"], item["name"], taken)
                taken.add(item["out"].lower())
                self.items[item["id"]] = {**item, "state": "waiting"}
                added += 1
            self.touch()
        self.save()
        return {"added": added, "known": len(new) - added}

    def add_files(self, paths: list[Path], root: Path | None = None) -> dict:
        return self.add(self.described(paths, root))

    def described(self, paths: list[Path], root: Path | None = None) -> list[dict]:
        new = []
        for path in paths:
            try:
                about = path.stat()
            except OSError:
                continue  # gone since it was found
            folder = ""
            if root:
                # The root of a disk has no name: D:\ becomes D.
                top = root.name or root.drive.rstrip(":\\/") or "Disk"
                folder = "/".join([top, *path.parent.relative_to(root).parts])
            size, changed = about.st_size, about.st_mtime_ns
            new.append(
                {"from": "file", "path": str(path), "name": path.stem, "folder": folder, "size": size, "changed": changed}
            )
        return new

    def add_folder(self, folder: Path) -> dict:
        found = scan(folder)
        if not found:
            raise Problem(f'Tidak ada video atau audio di folder "{folder.name or folder}".')
        return self.add_files(found, folder)

    def add_chosen(self, folders: list[Path], videos: list[Path]) -> dict:
        """What was ticked on the page: whole folders, and videos on their own."""
        new = [video for folder in folders for video in self.described(scan(folder), folder)] + self.described(videos)
        if not new:
            raise Problem("Tidak ada video atau audio di pilihan itu.")
        return self.add(new)

    def add_drive(self, found: list[tuple[str, dict]]) -> dict:
        if not found:
            raise Problem("Tidak ada video atau audio di pilihan itu.")
        return self.add(
            [
                {
                    "from": "drive",
                    "path": video["id"],
                    "name": Path(video["name"]).stem if Path(video["name"]).suffix.lower() in audio.KINDS else video["name"],
                    "suffix": Path(video["name"]).suffix,
                    "folder": folder,
                    "size": video["size"],
                    "changed": video["modifiedTime"],
                }
                for folder, video in found
            ]
        )

    def remove(self, ids: list[str]) -> None:
        with self.changed:
            for item_id in ids:
                self.items.pop(item_id, None)
            self.touch()
        self.save()

    def retry(self, ids: list[str]) -> None:
        with self.changed:
            for item_id in ids:
                item = self.items.get(item_id)
                if item and item["state"] == "failed":
                    # To the end of the list, in the order they are asked for.
                    self.items[item_id] = {**self.items.pop(item_id), "state": "waiting", "error": None}
            self.touch()
        self.save()

    def go(self) -> None:
        with self.changed:
            if self.waiting():
                self.running, self.paused, self.reason = True, False, None
            self.touch()
        self.save()

    def pause(self, reason: str | None = None) -> None:
        with self.changed:
            self.running, self.paused, self.reason = False, True, reason
            self.touch()
        self.save()

    def change(self, settings: dict) -> None:
        with self.changed:
            self.settings.update(settings)
            self.touch()
        self.save()

    def gpu_again(self) -> None:
        with self.changed:
            self.retry_gpu = True
            self.changed.notify_all()

    def touch(self) -> None:
        self.version += 1
        self.changed.notify_all()

    def save(self) -> None:
        with self.saving:
            with self.changed:
                state = {"running": self.running, "settings": self.settings, "items": list(self.items.values())}
            self.store.save(state)

    # Working. One thread has the model; another one makes the next video ready for it

    def run(self) -> None:
        try:
            self.engine.detect()
        except Halt as error:
            self.pause(str(error))
            return
        while True:
            item = self.next()
            began = time.monotonic()
            first = self.engine.loaded is None
            try:
                seconds = self.transcribe(item)
            except Cancelled:
                self.forget(item["id"])
            except Halt as error:
                self.forget(item["id"])
                self.pause(str(error))
            except Exception as error:  # noqa: BLE001 - one bad video must not end the queue
                self.forget(item["id"])
                if not isinstance(error, Problem):
                    traceback.print_exc()
                if "cuda" in str(error).lower():
                    # The GPU itself has a problem, so every other video would fail as well.
                    self.engine.unload()
                    self.pause(f"GPU bermasalah: {str(error)[:200]}")
                    continue
                reason = str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {str(error)[:200]}"
                self.finish(item["id"], state="failed", error=reason)
            else:
                self.finish(item["id"], state="done", seconds=seconds)
                if not first:  # loading the model says nothing about the videos to come
                    with self.changed:
                        self.heard += item["size"]
                        self.spent += time.monotonic() - began

    def finish(self, item_id: str, **result) -> None:
        with self.changed:
            if item_id in self.items:
                self.items[item_id].update(result)
            self.current, self.step = None, {}
            if not self.waiting():
                self.running = False
            self.touch()
        self.save()

    def next(self) -> dict:
        """Waits for a video to work on, and has it and the one after it made ready."""
        with self.changed:
            self.current, self.step = None, {}
            while not self.running or not self.waiting():
                if self.retry_gpu:
                    self.retry_gpu = False
                    self.engine.try_gpu_again()
                if not self.waiting():
                    self.engine.unload()  # the memory of the GPU is free for something else
                stay_awake(False)
                self.changed.wait()
            stay_awake(True)
            front = self.waiting()[:AHEAD]
            for item_id in [i for i in self.ready if i not in {item["id"] for item in front}]:
                self.forget(item_id)
            for item in front:
                before = self.ready.get(item["id"])
                # What stopped the queue may be solved by now.
                if before is None or (before.done() and isinstance(before.exception(), Halt)):
                    self.ready[item["id"]] = self.preparing.submit(self.prepare, dict(item))
            self.current = front[0]["id"]
            return dict(front[0])

    def forget(self, item_id: str) -> None:
        with self.changed:
            self.ready.pop(item_id, None)

    def show(self, item_id: str, step: str, done: float = 0, total: float = 0) -> None:
        """Tells the page how far a video is. Also where work on it waits during a pause, and ends when it is taken out."""
        with self.changed:
            while not self.running and item_id in self.items:
                stay_awake(False)
                self.changed.wait()
                stay_awake(True)
            if item_id not in self.items:
                raise Cancelled
            if item_id == self.current:
                self.step = {"step": step, "done": done, "total": total}

    def prepare(self, item: dict):
        """The sound of a video, and where people speak in it."""

        def tell(step: str):
            return lambda done=0, total=0: self.show(item["id"], step, done, total)

        fetched = None
        try:
            path = Path(item["path"])
            if item["from"] == "drive":
                path = self.store.data / "unduhan" / f"{item['id']}{item['suffix']}"
                tell("download")()
                self.drive.download(item["path"], path, item["size"], tell("download"))
                fetched = path
            tell("audio")()
            sound = audio.decode(path, tell("audio"))
        finally:
            if fetched:
                fetched.unlink(missing_ok=True)
        tell("speech")()
        pieces = self.find_speech(audio.loudness(sound))
        if not pieces:
            raise Problem("Tidak ada ucapan yang terdengar.")
        return sound, pieces

    def load_model(self, item_id: str) -> None:
        # Twice when the GPU turns out not to work: the processor may take another model.
        while self.engine.loaded != self.model():
            self.show(item_id, "load")
            self.engine.load(self.model(), lambda done, total: self.show(item_id, "model", done, total))
            with self.changed:
                self.touch()

    def transcribe(self, item: dict) -> float:
        sound, pieces = self.ready[item["id"]].result()
        self.load_model(item["id"])
        with self.changed:
            settings = dict(self.settings)
        clips = [sound[round(a * SAMPLE_RATE) : round(b * SAMPLE_RATE)] for a, b in pieces]
        language, found = self.listen(item, clips, settings)
        self.forget(item["id"])
        seconds = round(len(sound) / SAMPLE_RATE, 1)
        rows = [
            {
                "start": round(a, 2),
                "end": round(b, 2),
                "text": " ".join(s["text"] for s in attempt.segments),
                "segments": attempt.segments,
            }
            for (a, b), attempt in zip(pieces, found, strict=True)
        ]
        transcript = {"id": item["id"], "model": self.engine.loaded, "language": language, "seconds": seconds, "rows": rows}
        self.store.write(item, transcript)
        return seconds

    def listen(self, item: dict, clips: list, settings: dict) -> tuple[str, list]:
        best, sure = [None] * len(clips), [False] * len(clips)
        batch = self.engine.batch
        language = settings["language"]

        def tell():
            self.show(item["id"], "text", sum(sure), len(clips))

        def ask(todo: list[int], action):
            """Runs the model on the first pieces of `todo`, on fewer when they do not fit."""
            nonlocal batch
            while True:
                some = todo[:batch]
                try:
                    return some, action([audio.loudness(clips[i]) for i in some])
                except RuntimeError as error:
                    if not is_out_of_memory(error):
                        raise
                    if batch == 1:
                        raise Halt("Memori GPU tidak cukup. Tutup game atau aplikasi berat lain, lalu klik Resume.") from None
                batch //= 2

        # The longest first: pieces of the same length make the least idle work, and what does not fit shows at once.
        order = sorted(range(len(clips)), key=lambda i: -len(clips[i]))
        tell()
        if language == "auto":
            _, language = ask(order, self.engine.language)
        for temperature in TEMPERATURES:
            todo = [i for i in order if not sure[i]]
            while todo:
                tell()
                some, attempts = ask(todo, lambda c, t=temperature: self.engine.transcribe(c, language, settings["hint"], t))
                for i, attempt in zip(some, attempts, strict=True):
                    if best[i] is None or attempt.good or attempt.score > best[i].score:
                        best[i] = attempt
                    sure[i] = attempt.good or temperature == TEMPERATURES[-1]
                todo = todo[len(some) :]
        return language, best


def check(settings: dict) -> dict:
    """Only what the page may change, and only values the model takes."""
    clean = {}
    if settings.get("language") in LANGUAGES:
        clean["language"] = settings["language"]
    if settings.get("model") in MODELS:
        clean["model"] = settings["model"]
    if isinstance(settings.get("hint"), str):
        clean["hint"] = " ".join(settings["hint"].split())[:HINT]
    return clean
