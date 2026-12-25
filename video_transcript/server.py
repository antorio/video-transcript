"""The page and its small JSON API, for this computer only."""

import mimetypes
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import Halt, Problem
from .drive import DRIVES, SHARED
from .exports import export
from .store import file_name
from .work import Work, check, look

MARK = "x-video-transcript"
WEB = Path(__file__).parent / "web"


class Guard:
    """Keeps other web sites out: they can reach this computer's own addresses through the user's browser.

    With a key the page may have a public address. It then answers under any name, but only to a browser that came in
    through the link with the key, which becomes a cookie there.
    """

    def __init__(self, app, port: int, key: str):
        self.app, self.key, self.hosts = app, key, {f"127.0.0.1:{port}", f"localhost:{port}"}

    def right(self, given: str | None) -> bool:
        return secrets.compare_digest((given or "").encode(), self.key.encode())

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            if self.key and request.url.path == "/" and self.right(request.query_params.get("key")):
                inside = RedirectResponse("/", 303)
                inside.set_cookie("key", self.key, httponly=True, secure=True, samesite="lax")
                return await inside(scope, receive, send)
            if self.key and not self.right(request.cookies.get("key")):
                text = "Buka lewat link yang lengkap, termasuk kode setelah ?key="
                return await PlainTextResponse(text, 403)(scope, receive, send)
            right = self.key or request.headers.get("host") in self.hosts
            # Another site can send a form here, but not with this header.
            if not right or (scope["method"] != "GET" and request.headers.get(MARK) != "1"):
                return await PlainTextResponse("Permintaan ditolak.", 403)(scope, receive, send)
        await self.app(scope, receive, send)


class Ids(BaseModel):
    ids: list[str] = Field(max_length=100_000)


class Paths(BaseModel):
    folders: list[Path] = []
    videos: list[Path] = []


class Choice(BaseModel):
    folders: list[dict[Literal["id", "name"], str]] = []
    videos: list[str] = []
    folder: str = ""  # the name of the folder the videos are in


def show_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)], check=False)


def create(work: Work, port: int, ask, show, key: str = "", mounted: Path | None = None) -> FastAPI:
    """`ask` opens the computer's own window to choose in, and `show` a folder. Both are None where that cannot be:
    the page then shows the folders itself, and gives the results as a download. `key` is for a page with a public
    address, and `mounted` is where Google Drive is, when it is a folder of this computer."""
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.add_middleware(Guard, port=port, key=key)
    drive, window, used = work.drive, threading.Lock(), time.monotonic()

    @api.middleware("http")
    async def fresh(request: Request, call_next):
        nonlocal used
        response = await call_next(request)
        # An open page asks for these two by itself, also when nobody looks at it.
        if response.status_code < 400 and request.url.path not in ("/api/state", "/api/items"):
            used = time.monotonic()
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        response.headers[MARK] = "1"
        return response

    @api.exception_handler(Problem)
    @api.exception_handler(Halt)
    async def problem(request: Request, error: Exception):
        return JSONResponse({"detail": str(error)}, 409)

    @api.exception_handler(httpx.HTTPError)
    async def offline(request: Request, error: httpx.HTTPError):
        return JSONResponse({"detail": "Google Drive tidak menjawab. Cek internetnya, lalu coba lagi."}, 502)

    @api.exception_handler(KeyError)
    async def missing(request: Request, error: KeyError):
        return JSONResponse({"detail": "Tidak ditemukan."}, 404)

    # The list

    @api.get("/api/state")
    def state():
        about = {"picker": ask is not None, "screen": show is not None, "mounted": mounted is not None}
        return {**work.state(), **about, "idle": round(time.monotonic() - used)}

    @api.get("/api/items")
    def items():
        return work.listed()

    @api.post("/api/pick/{kind}")
    def pick(kind: Literal["folder", "files"]):
        """Opens the computer's own window and waits until the user has chosen."""
        if not window.acquire(blocking=False):
            raise Problem("Jendela pilihannya sudah terbuka. Mungkin tertutup jendela lain.")
        try:
            chosen = ask(kind)
        finally:
            window.release()
        if not chosen:
            return {"added": 0, "known": 0}
        return work.add_folder(chosen[0]) if kind == "folder" else work.add_files(chosen)

    @api.get("/api/look")
    def inside(folder: Path | None = None):
        return look(folder or mounted or Path.home())

    @api.post("/api/add")
    def add_chosen(chosen: Paths):
        return work.add_chosen(chosen.folders, chosen.videos)

    @api.post("/api/start")
    def start():
        work.go()
        return state()

    @api.post("/api/pause")
    def pause():
        work.pause()
        return state()

    @api.post("/api/remove")
    def remove(chosen: Ids):
        work.remove(chosen.ids)
        return state()

    @api.post("/api/retry")
    def retry(chosen: Ids):
        work.retry(chosen.ids)
        return state()

    @api.post("/api/settings")
    def settings(new: dict):
        work.change(check(new))
        return state()

    @api.post("/api/gpu")
    def gpu():
        work.gpu_again()
        return state()

    @api.post("/api/results")
    def results():
        show(work.store.results)
        return {}

    @api.get("/api/results.zip")
    def packed():
        def pieces():
            with tempfile.TemporaryFile() as file:
                work.store.pack(file)
                file.seek(0)
                while piece := file.read(1 << 18):
                    yield piece

        headers = {"Content-Disposition": 'attachment; filename="Transkrip Video.zip"'}
        return StreamingResponse(pieces(), headers=headers, media_type="application/zip")

    # One transcript

    @api.get("/api/items/{item_id}")
    def transcript(item_id: str):
        item, found = work.item(item_id), work.store.read(item_id)
        rows = [{k: row[k] for k in ("start", "end", "text")} for row in found["rows"] if row["text"]]
        media = item["from"] == "file" and Path(item["path"]).is_file()
        return {"name": item["name"], "folder": item["folder"], "seconds": found["seconds"], "rows": rows, "media": media}

    @api.get("/api/items/{item_id}/media")
    def media(item_id: str):
        item = work.item(item_id)
        if item["from"] != "file" or not Path(item["path"]).is_file():
            raise HTTPException(404, "File-nya tidak ada di komputer ini.")
        return FileResponse(item["path"], media_type=mimetypes.guess_type(item["path"])[0] or "video/mp4")

    @api.get("/api/items/{item_id}/{kind}")
    def file(item_id: str, kind: Literal["txt", "srt", "vtt"]):
        name = quote(f"{file_name(work.item(item_id)['name'])}.{kind}")
        types = {"txt": "text/plain", "srt": "application/x-subrip", "vtt": "text/vtt"}
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{name}"}
        return PlainTextResponse(export(kind, work.store.read(item_id)["rows"]), headers=headers, media_type=types[kind])

    # Google Drive

    @api.post("/api/drive/client")
    def client(content: dict):
        drive.set_client(content)
        return drive.state()

    @api.post("/api/drive/connect")
    def connect():
        return {"address": drive.begin(f"http://127.0.0.1:{port}/api/drive/callback")}

    @api.get("/api/drive/callback")
    def callback(state: str = "", code: str = "", error: str = ""):
        text = "Google Drive sudah terhubung. Tab ini boleh ditutup."
        try:
            if error:
                raise Problem("Google Drive tidak jadi dihubungkan.")
            drive.finish(state, code)
        except (Problem, Halt) as reason:
            text = str(reason)
        return HTMLResponse(
            '<!doctype html><html lang="id"><meta charset="utf-8"><title>Transkrip Video/Audio</title>'
            f'<link rel="stylesheet" href="/style.css"><main><p>{text}</p></main></html>'
        )

    @api.post("/api/drive/disconnect")
    def disconnect():
        drive.disconnect()
        return drive.state()

    @api.get("/api/drive/look")
    def look_drive(folder: str = "root"):
        if folder not in (SHARED, DRIVES) and not folder.replace("-", "").replace("_", "").isalnum():
            raise KeyError(folder)
        return drive.look(folder)

    @api.post("/api/drive/add")
    def add(chosen: Choice):
        found = [pair for folder in chosen.folders for pair in drive.walk(folder["id"], folder["name"].replace("/", "-"))]
        found += [(chosen.folder.replace("/", "-"), drive.file(video)) for video in chosen.videos]
        found = [(folder, {**video, "size": int(video["size"])}) for folder, video in found]
        # A video can be in a chosen folder and ticked itself.
        return work.add_drive(list({video["id"]: (folder, video) for folder, video in reversed(found)}.values())[::-1])

    api.mount("/", StaticFiles(directory=WEB, html=True))
    return api
