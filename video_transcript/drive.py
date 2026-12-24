"""Google Drive, for reading only: signing in, looking into folders, and downloading videos.

Signing in needs an OAuth client of the type "Desktop app" from the user's own Google Cloud project (see the README).
It and the sign-in are kept in data/, and only go to Google.
"""

import base64
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx

from . import Halt, Problem
from .audio import KINDS
from .fetch import download
from .store import read_json, write

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
API = "https://www.googleapis.com/drive/v3"
TOKEN = "https://oauth2.googleapis.com/token"
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
FIELDS = "nextPageToken,files(id,name,mimeType,size,modifiedTime,shortcutDetails(targetId,targetMimeType))"
# Entries of the first page that are not folders themselves.
SHARED, DRIVES = "shared", "drives"


def is_video(file: dict) -> bool:
    return file["mimeType"].startswith(("video/", "audio/")) or Path(file["name"]).suffix.lower() in KINDS


class Drive:
    def __init__(self, data: Path, http: httpx.Client | None = None):
        self.client_file, self.token_file = data / "google-client.json", data / "google-token.json"
        self.http = http or httpx.Client(timeout=30, follow_redirects=True)
        self.lock = threading.Lock()
        self.access, self.until = "", 0.0
        self.asked: tuple[str, str, str] | None = None  # state, verifier and address of the sign-in that is going on

    def state(self) -> dict:
        saved = read_json(self.token_file, {})
        return {"client": self.client_file.is_file(), "connected": bool(saved), "email": saved.get("email", "")}

    # Signing in

    def set_client(self, content: dict) -> None:
        client = content.get("installed")
        if not isinstance(client, dict) or not client.get("client_id") or not client.get("client_secret"):
            raise Problem('Ini bukan file kunci yang tepat. Pilih JSON dari OAuth client dengan tipe "Desktop app".')
        write(self.client_file, json.dumps({k: client[k] for k in ("client_id", "client_secret")}))

    def begin(self, address: str) -> str:
        """The page at Google where the user signs in. Google then sends the browser back to `address`."""
        client = read_json(self.client_file, None)
        if not client:
            raise Problem("File kunci Google belum dipasang.")
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        self.asked = state, verifier, address
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            {
                "client_id": client["client_id"],
                "redirect_uri": address,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )

    def finish(self, state: str, code: str) -> None:
        asked, self.asked = self.asked, None
        if not asked or not secrets.compare_digest(asked[0].encode(), state.encode()):
            raise Problem("Proses masuknya sudah kedaluwarsa. Ulangi dari app.")
        answer = self.http.post(
            TOKEN,
            data={
                **read_json(self.client_file, {}),
                "code": code,
                "code_verifier": asked[1],
                "redirect_uri": asked[2],
                "grant_type": "authorization_code",
            },
        )
        found = answer.json() if answer.is_success else {}
        if SCOPE not in found.get("scope", "").split() or "refresh_token" not in found:
            raise Problem("Izin melihat file Google Drive belum diberikan. Ulangi, lalu centang izinnya.")
        with self.lock:
            self.access, self.until = found["access_token"], time.monotonic() + found["expires_in"] - 60
        email = self.get("about", fields="user(emailAddress)")["user"]["emailAddress"]
        write(self.token_file, json.dumps({"refresh_token": found["refresh_token"], "email": email}))

    def disconnect(self) -> None:
        saved = read_json(self.token_file, {})
        if saved:
            try:
                self.http.post("https://oauth2.googleapis.com/revoke", data={"token": saved["refresh_token"]})
            except httpx.HTTPError:
                pass  # forgotten here either way
        self.forget()

    def forget(self) -> None:
        with self.lock:
            self.access, self.until = "", 0.0
        self.token_file.unlink(missing_ok=True)

    def headers(self) -> dict:
        with self.lock:
            if time.monotonic() >= self.until:
                saved = read_json(self.token_file, None)
                if not saved:
                    raise Halt("Google Drive belum terhubung. Hubungkan dulu, lalu klik Resume.")
                data = {**read_json(self.client_file, {}), "refresh_token": saved["refresh_token"]}
                answer = self.http.post(TOKEN, data={**data, "grant_type": "refresh_token"})
                if answer.status_code in (400, 401):
                    self.token_file.unlink(missing_ok=True)
                    raise Halt("Sambungan ke Google Drive sudah berakhir. Hubungkan lagi, lalu klik Resume.")
                found = answer.raise_for_status().json()
                self.access, self.until = found["access_token"], time.monotonic() + found["expires_in"] - 60
            return {"Authorization": f"Bearer {self.access}"}

    # Looking around

    def get(self, path: str, **query) -> dict:
        for wait in (1, 4, None):
            answer = self.http.get(f"{API}/{path}", params=query, headers=self.headers())
            # Google answers 403 as well when it is asked too often.
            busy = answer.status_code in (429, 500, 502, 503) or "rateLimitExceeded" in answer.text
            if not busy or wait is None:
                break
            time.sleep(wait)
        if answer.status_code == 404:
            raise Problem("Folder atau file itu tidak ada lagi di Google Drive.")
        if answer.status_code == 403 and "accessNotConfigured" in answer.text:
            raise Problem("Google Drive API belum aktif di project Google Cloud-nya.")
        return answer.raise_for_status().json()

    def pages(self, path: str, key: str, **query) -> list[dict]:
        found, page = [], {}
        while True:
            answer = self.get(path, **query, **page)
            found += answer.get(key, [])
            if not answer.get("nextPageToken"):
                return found
            page = {"pageToken": answer["nextPageToken"]}

    def look(self, folder: str) -> dict:
        """The folders and videos in a folder, in the order of their names."""
        if folder == DRIVES:
            drives = self.pages("drives", "drives", pageSize=100, fields="nextPageToken,drives(id,name)")
            return {"folders": [{"id": d["id"], "name": d["name"]} for d in drives], "videos": []}
        where = "sharedWithMe" if folder == SHARED else f"'{folder}' in parents"
        files = self.pages(
            "files",
            "files",
            q=f"{where} and trashed = false",
            pageSize=1000,
            orderBy="name_natural",
            fields=FIELDS,
            supportsAllDrives="true",
            includeItemsFromAllDrives="true",
        )
        folders, videos = [], []
        for file in files:
            if file["mimeType"] == SHORTCUT:
                target = file.get("shortcutDetails", {})
                if target.get("targetMimeType") == FOLDER:
                    file = {**file, "id": target["targetId"], "mimeType": FOLDER}
                elif target.get("targetMimeType", "").startswith(("video/", "audio/")):
                    file = {**self.file(target["targetId"]), "name": file["name"]}
            if file["mimeType"] == FOLDER:
                folders.append({"id": file["id"], "name": file["name"]})
            elif is_video(file) and "size" in file:
                videos.append({k: file[k] for k in ("id", "name", "modifiedTime")} | {"size": int(file["size"])})
        return {"folders": folders, "videos": videos}

    def file(self, file_id: str) -> dict:
        return self.get(f"files/{quote(file_id)}", fields="id,name,mimeType,size,modifiedTime", supportsAllDrives="true")

    def walk(self, folder: str, name: str) -> list[tuple[str, dict]]:
        """Every video below a folder, with the path of the folder it is in."""
        found, todo, seen = [], [(folder, name)], set()
        while todo:
            folder, path = todo.pop(0)
            if folder in seen:  # shortcuts can lead in a circle
                continue
            seen.add(folder)
            inside = self.look(folder)
            found += [(path, video) for video in inside["videos"]]
            todo += [(f["id"], f"{path}/{f['name'].replace('/', '-')}") for f in inside["folders"]]
        return found

    def download(self, file_id: str, path: Path, size: int, progress) -> None:
        address = f"{API}/files/{quote(file_id)}?alt=media&supportsAllDrives=true"
        try:
            download(address, path, size, progress, self.headers, self.http)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise Problem("Video ini tidak ada lagi di Google Drive.") from error
            raise Problem("Google Drive tidak mengizinkan video ini diunduh.") from error
