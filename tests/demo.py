"""The app with stand-ins for Whisper and Google, to work on the page without a GPU:

python -m tests.demo <an empty folder>

"Pilih folder" and "Pilih file" add made-up videos instead of opening a window, and the transcripts are made up as well.
With "cpu" behind it there is a GPU that does not work, and with "server" there is no screen, as on a Linux server.
"""

import sys
import time
from pathlib import Path

import uvicorn

from video_transcript.drive import Drive
from video_transcript.engine import Device
from video_transcript.server import create
from video_transcript.work import Work

from .fakes import FakeEngine, FakeGoogle, loud_parts, make_video

PORT = 8420
NAMES = (
    "Hari 1/Wawancara Pak Harjo di pasar.mp4",
    "Hari 1/Suasana pasar pagi.mp4",
    "Hari 1/Bagian 2.mp4",
    "Hari 2/Kunjungan ke perajin batik, sesi panjang dengan tanya jawab bersama seluruh peserta dan penutupan oleh ketua.mp4",
    "Hari 2/Bagian 10.mp4",
    "Rapat redaksi.mp4",
)


class SlowEngine(FakeEngine):
    batch = 2

    def __init__(self, device=None):
        self.given = device

    def detect(self):
        super().detect()
        self.device = self.given or self.device

    def load(self, name, progress):
        for i in range(11):
            progress(i, 10)
            time.sleep(0.2)
        super().load(name, progress)

    def transcribe(self, *given):
        time.sleep(0.6)
        return super().transcribe(*given)


def main(home: Path, *flags: str) -> None:
    videos = home / "Liputan Yogyakarta"
    for i, name in enumerate(NAMES):
        if not (videos / name).exists():
            make_video(videos / name, 60 + 25 * i)
    (videos / "Hari 1/Rusak.mp4").write_bytes(b"broken")
    google = FakeGoogle((videos / NAMES[0]).read_bytes())
    processor = Device(
        "cpu",
        "Intel Core i5",
        note="NVIDIA GeForce GTX 1050 belum bisa dipakai. Perbarui driver NVIDIA, lalu buka app ini lagi.",
    )
    work = Work(home, SlowEngine(processor if "cpu" in flags else None), Drive(home / "data", google.client()), loud_parts)
    work.start()
    chosen = {"folder": [videos], "files": [videos / NAMES[-1]]}
    window = (None, None) if "server" in flags else (chosen.get, print)
    uvicorn.run(create(work, PORT, *window), host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
