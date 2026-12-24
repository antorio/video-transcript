"""Stand-ins for Whisper, the speech detector, videos and Google, for the tests and tests/demo.py."""

import json
from pathlib import Path
from urllib.parse import parse_qs

import av
import httpx
import numpy as np

from video_transcript import SAMPLE_RATE, speech
from video_transcript.drive import FOLDER, SCOPE, SHORTCUT
from video_transcript.engine import Attempt, Device

WORDS = (
    "Selamat pagi, terima kasih sudah hadir. Hari ini kita bahas jadwal produksi untuk bulan depan, terutama lokasi "
    "syuting di Bandung yang izinnya baru keluar kemarin. Tim kamera berangkat hari Selasa, lalu tim suara menyusul "
    "sehari setelahnya. Kalau ada perubahan, kabari saya sebelum Jumat supaya pesanan alatnya masih bisa diubah. "
).split()


def make_video(path: Path, seconds: int, sound: bool = True, late: float = 0.0) -> Path:
    """A small video, loud for four seconds and quiet for one, over and over."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as file:
        picture = file.add_stream("mpeg4", rate=5)
        picture.width, picture.height, picture.pix_fmt = 160, 90, "yuv420p"
        voice = file.add_stream("aac", rate=SAMPLE_RATE, layout="mono") if sound else None
        for i in range(seconds * 5):
            image = np.full((90, 160, 3), 40 + i % 60, np.uint8)
            file.mux(picture.encode(av.VideoFrame.from_ndarray(image, format="rgb24")))
        file.mux(picture.encode())
        if voice:
            noise = np.random.default_rng(1).normal(0, 3000, SAMPLE_RATE * seconds - round(late * SAMPLE_RATE))
            noise[np.arange(len(noise)) // SAMPLE_RATE % 5 == 4] /= 200
            for at in range(0, len(noise), 1024):
                frame = av.AudioFrame.from_ndarray(noise[None, at : at + 1024].astype(np.int16), format="s16", layout="mono")
                frame.sample_rate, frame.pts = SAMPLE_RATE, at + round(late * SAMPLE_RATE)
                file.mux(voice.encode(frame))
            file.mux(voice.encode())
    return path


def loud_parts(sound: np.ndarray) -> list[tuple[float, float]]:
    """Speech by loudness alone."""
    step = SAMPLE_RATE // 5
    loud = np.sqrt(np.mean(sound[: len(sound) // step * step].reshape(-1, step) ** 2, axis=1)) > 0.02
    parts, start = [], None
    for i, value in enumerate([*loud, False]):
        if value and start is None:
            start = i
        elif not value and start is not None:
            parts.append((start / 5, i / 5))
            start = None
    return speech.join(parts)


class FakeEngine:
    device, loaded, batch = None, None, 4

    def detect(self):
        self.device = Device("cuda", "NVIDIA GeForce RTX 3060", 12288)

    def default(self):
        return "large-v3"

    def load(self, name, progress):
        self.loaded = name

    def unload(self):
        self.loaded = None

    def try_gpu_again(self):
        self.detect()

    def language(self, clips):
        return "en"

    def transcribe(self, clips, language, hint, temperature):
        found = []
        for clip in clips:
            at, length = int(np.abs(clip[:1600]).sum() * 97) % len(WORDS), len(clip) / SAMPLE_RATE
            words = [WORDS[(at + i) % len(WORDS)] for i in range(max(2, int(length * 2.2)))]
            half = len(words) // 2
            halves = [(0, length / 2, words[:half]), (length / 2, length, words[half:])]
            segments = [{"start": round(a, 2), "end": round(b, 2), "text": " ".join(w)} for a, b, w in halves]
            found.append(Attempt(segments, True, -0.3))
        return found


class FakeGoogle:
    """Answers like Google's sign-in and Drive, from a small tree of folders."""

    def __init__(self, video: bytes = b"video"):
        self.video, self.codes, self.revoked, self.expired = video, {"good": SCOPE, "unticked": "openid"}, [], False
        self.inside = {
            "root": [
                self.folder("liputan", "Liputan 2026"),
                self.folder("rapat", "Rapat redaksi"),
                self.clip("v1", "Pembukaan.mp4"),
            ],
            "liputan": [self.clip("v2", "Bagian 1.mp4"), self.clip("v3", "Bagian 2.mov"), self.folder("jogja", "Yogyakarta")],
            "jogja": [
                self.clip("v4", "Wawancara dengan perajin batik di Giriloyo.mp4"),
                {
                    "id": "s1",
                    "name": "Balik",
                    "mimeType": SHORTCUT,
                    "shortcutDetails": {"targetId": "liputan", "targetMimeType": FOLDER},
                },
                {"id": "d1", "name": "Naskah", "mimeType": "application/vnd.google-apps.document"},
            ],
            "rapat": [],
            "shared": [self.clip("v5", "Dari klien.mp4")],
        }

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.answer))

    def folder(self, folder_id, name):
        return {"id": folder_id, "name": name, "mimeType": FOLDER}

    def clip(self, file_id, name):
        size = str(len(self.video))
        return {"id": file_id, "name": name, "mimeType": "video/mp4", "size": size, "modifiedTime": "2026-12-01T00:00:00Z"}

    def answer(self, request: httpx.Request) -> httpx.Response:
        url, query = request.url, dict(request.url.params)
        if url.host == "oauth2.googleapis.com":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if url.path == "/revoke":
                self.revoked.append(form["token"])
                return httpx.Response(200)
            if form["grant_type"] == "refresh_token":
                if self.expired:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={"access_token": "again", "expires_in": 3600})
            scope = self.codes.get(form["code"])
            if not scope or not form.get("code_verifier"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": scope})
        assert request.headers["authorization"].startswith("Bearer ")
        path = url.path.removeprefix("/drive/v3/")
        if path == "about":
            return httpx.Response(200, json={"user": {"emailAddress": "redaksi@example.com"}})
        if path == "drives":
            return httpx.Response(200, json={"drives": [{"id": "rapat", "name": "Arsip kantor"}]})
        if path == "files":
            folder = "shared" if query["q"].startswith("sharedWithMe") else query["q"].split("'")[1]
            files = self.inside[folder]
            # One file a page, to see that all pages are asked for.
            at = int(query.get("pageToken", 0))
            more = {"nextPageToken": str(at + 1)} if at + 1 < len(files) else {}
            return httpx.Response(200, json={"files": files[at : at + 1], **more})
        every = {file["id"]: file for files in self.inside.values() for file in files}
        file = every.get(path.removeprefix("files/"))
        if not file:
            return httpx.Response(404, json={})
        return httpx.Response(200, content=self.video) if query.get("alt") == "media" else httpx.Response(200, json=file)


CLIENT = json.loads('{"installed": {"client_id": "c", "client_secret": "s", "project_id": "p"}}')
