"""The list, Google Drive and the page's API together, with stand-ins for Whisper and Google."""

import io
import time
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from video_transcript import Halt, Problem
from video_transcript.drive import Drive
from video_transcript.server import create
from video_transcript.work import Work

from .fakes import CLIENT, FakeEngine, FakeGoogle, loud_parts, make_video


def until(true, seconds=8):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "took too long"
        time.sleep(0.01)


def states(work):
    return [item["state"] for item in work.items.values()]


@pytest.fixture
def videos(tmp_path):
    folder = tmp_path / "Liputan"
    for name in ("Bagian 1.mp4", "Bagian 2.mp4", "Hari 2/Bagian 1.mp4"):
        make_video(folder / name, 22)
    return folder


@pytest.fixture
def make(tmp_path):
    def new(engine=None, google=None):
        drive = Drive(tmp_path / "home" / "data", (google or FakeGoogle()).client())
        return Work(tmp_path / "home", engine or FakeEngine(), drive, loud_parts)

    return new


def test_a_folder_becomes_files(make, videos, tmp_path):
    work = make()
    assert work.add_folder(videos) == {"added": 3, "known": 0}
    assert work.add_folder(videos) == {"added": 0, "known": 3}
    work.start()
    time.sleep(0.1)
    assert states(work) == ["waiting"] * 3  # nothing starts by itself
    work.go()
    until(lambda: states(work) == ["done"] * 3)
    results = tmp_path / "home" / "hasil" / "Liputan"
    assert {p.relative_to(results).as_posix() for p in results.rglob("*.*")} == {
        f"{name}.{kind}" for name in ("Bagian 1", "Bagian 2", "Hari 2/Bagian 1") for kind in ("txt", "srt", "vtt")
    }
    assert (results / "Bagian 1.srt").read_text("utf-8").startswith("1\n00:00:00,000 --> 00:00:")
    until(lambda: work.engine.loaded is None)  # the GPU is free again
    assert work.state()["running"] is False


def test_a_bad_video_does_not_stop_the_others(make, videos):
    (videos / "Bagian 1.mp4").write_bytes(b"broken")
    work = make()
    work.add_folder(videos)
    work.start()
    work.go()
    until(lambda: "waiting" not in states(work))
    assert states(work) == ["failed", "done", "done"]
    broken = next(iter(work.items.values()))
    assert "rusak" in broken["error"]
    # Copied again, it is a new file; the old entry still points to the same place.
    make_video(videos / "Bagian 1.mp4", 6)
    work.retry([broken["id"]])
    work.go()
    until(lambda: states(work) == ["done"] * 3)


def test_the_list_survives_a_restart(make, videos):
    first = make()
    first.add_folder(videos)
    first.change({"language": "en"})
    first.go()
    second = make()
    assert second.settings["language"] == "en"
    second.start()
    until(lambda: states(second) == ["done"] * 3)


def test_pausing_and_taking_out_the_current_video(make, videos):
    class Slow(FakeEngine):
        batch = 1

        def transcribe(self, *given):
            time.sleep(0.1)
            return super().transcribe(*given)

    work = make(Slow())
    work.add_folder(videos)
    work.start()
    work.go()
    until(lambda: work.step.get("step") == "text")
    work.pause()
    time.sleep(0.3)
    held = dict(work.step)
    time.sleep(0.3)
    assert work.step == held and work.state()["current"]
    current = work.current
    work.remove([current])
    until(lambda: work.current is None)
    assert work.state()["paused"]  # also with no video in the middle
    work.go()
    assert not work.state()["paused"]
    until(lambda: states(work) == ["done"] * 2)
    assert current not in work.items


def test_unsure_pieces_get_more_tries_and_the_best_is_kept(make, videos):
    tried = []

    class Unsure(FakeEngine):
        def transcribe(self, clips, language, hint, temperature):
            tried.append((temperature, len(clips), hint))
            found = super().transcribe(clips, language, hint, temperature)
            for attempt in found:
                attempt.good, attempt.score = False, -1.5 - abs(temperature - 0.4)
                attempt.segments = [{"start": 0, "end": 1, "text": f"suhu {temperature}"}]
            return found

    work = make(Unsure())
    work.change({"hint": "Budi"})
    work.add_files([videos / "Bagian 1.mp4"])
    work.start()
    work.go()
    until(lambda: states(work) == ["done"])
    assert [t for t, _, _ in tried] == [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    assert {hint for _, _, hint in tried} == {"Budi"}
    rows = work.store.read(next(iter(work.items)))["rows"]
    assert {row["text"] for row in rows} == {"suhu 0.4"}


def test_a_full_gpu_gets_fewer_pieces(make, videos):
    sizes = []

    class Small(FakeEngine):
        def transcribe(self, clips, *rest):
            sizes.append(len(clips))
            if len(clips) > 1:
                raise RuntimeError("CUDA failed with error out of memory")
            return super().transcribe(clips, *rest)

    work = make(Small())
    work.add_files([make_video(videos / "long.mp4", 100)])
    work.start()
    work.go()
    until(lambda: states(work) == ["done"])
    assert sizes[:3] == [4, 2, 1] and set(sizes[3:]) == {1}


def test_a_problem_of_the_gpu_pauses_instead_of_failing_everything(make, videos):
    class Lost(FakeEngine):
        broken = True

        def transcribe(self, *given):
            if self.broken:
                raise RuntimeError("CUDA failed with error unknown error")
            return super().transcribe(*given)

    work = make(Lost())
    work.add_folder(videos)
    work.start()
    work.go()
    until(lambda: work.reason)
    assert "GPU bermasalah" in work.reason and states(work) == ["waiting"] * 3
    work.engine.broken = False
    work.go()
    until(lambda: states(work) == ["done"] * 3)


def test_the_processor_takes_its_own_model_when_the_gpu_fails(make, videos):
    class Falls(FakeEngine):
        def default(self):
            return "large-v3" if self.device.kind == "cuda" else "large-v3-turbo"

        def load(self, name, progress):
            if self.device.kind == "cuda":
                self.device = type(self.device)("cpu", "Intel", note="GPU tidak bisa dipakai")
            else:
                self.loaded = name

    work = make(Falls())
    work.add_files([videos / "Bagian 1.mp4"])
    work.start()
    work.go()
    until(lambda: states(work) == ["done"])
    assert work.store.read(next(iter(work.items)))["model"] == "large-v3-turbo"


# Google Drive


def sign_in(drive, code="good"):
    drive.set_client(CLIENT)
    asked = parse_qs(urlsplit(drive.begin("http://127.0.0.1:8420/api/drive/callback")).query)
    drive.finish(asked["state"][0], code)


def test_signing_in_to_drive(make):
    google = FakeGoogle()
    drive = make(google=google).drive
    with pytest.raises(Problem, match="Desktop app"):
        drive.set_client({"web": {"client_id": "c", "client_secret": "s"}})
    with pytest.raises(Problem, match="centang"):
        sign_in(drive, "unticked")
    with pytest.raises(Problem, match="kedaluwarsa"):
        drive.finish("guessed", "good")
    sign_in(drive)
    assert drive.state() == {"client": True, "connected": True, "email": "redaksi@example.com"}
    drive.disconnect()
    assert google.revoked == ["r"] and not drive.state()["connected"]


def test_looking_into_drive(make):
    drive = make().drive
    sign_in(drive)
    top = drive.look("root")
    assert [f["name"] for f in top["folders"]] == ["Liputan 2026", "Rapat redaksi"]
    assert [v["name"] for v in top["videos"]] == ["Pembukaan.mp4"]
    assert drive.look("drives")["folders"] == [{"id": "rapat", "name": "Arsip kantor"}]
    # The shortcut back to the folder above does not go round in circles, and the document is no video.
    found = [(folder, video["name"]) for folder, video in drive.walk("liputan", "Liputan 2026")]
    assert found == [
        ("Liputan 2026", "Bagian 1.mp4"),
        ("Liputan 2026", "Bagian 2.mov"),
        ("Liputan 2026/Yogyakarta", "Wawancara dengan perajin batik di Giriloyo.mp4"),
    ]


def test_videos_from_drive_are_not_kept(make, videos, tmp_path):
    work = make(google=FakeGoogle((videos / "Bagian 1.mp4").read_bytes()))
    sign_in(work.drive)
    work.add_drive(work.drive.walk("liputan", "Liputan 2026"))
    work.start()
    work.go()
    until(lambda: states(work) == ["done"] * 3)
    assert (tmp_path / "home/hasil/Liputan 2026/Yogyakarta/Wawancara dengan perajin batik di Giriloyo.txt").is_file()
    assert not list((tmp_path / "home/data/unduhan").iterdir())


def test_an_expired_sign_in_pauses_the_list(make, videos):
    google = FakeGoogle((videos / "Bagian 1.mp4").read_bytes())
    work = make(google=google)
    sign_in(work.drive)
    work.add_drive(work.drive.walk("liputan", "Liputan 2026"))
    google.expired, work.drive.until = True, 0
    work.start()
    work.go()
    until(lambda: work.reason)
    assert "berakhir" in work.reason and states(work) == ["waiting"] * 3
    google.expired = False
    sign_in(work.drive)
    work.go()
    until(lambda: states(work) == ["done"] * 3)


# The page's API


@pytest.fixture
def page(make, videos):
    work = make()
    chosen = {"folder": [videos], "files": []}
    shown = []
    client = TestClient(create(work, 8420, lambda kind: chosen[kind], shown.append), base_url="http://127.0.0.1:8420")
    client.headers["X-Video-Transcript"] = "1"
    client.work, client.shown = work, shown
    return client


def test_other_sites_are_kept_out(page):
    assert page.get("/api/state").status_code == 200
    assert page.get("/api/state", headers={"Host": "evil.example"}).status_code == 403
    assert page.post("/api/start", headers={"X-Video-Transcript": ""}).status_code == 403


def test_from_picking_to_reading(page):
    assert page.post("/api/pick/files").json() == {"added": 0, "known": 0}  # the window was closed
    assert page.post("/api/pick/folder").json() == {"added": 3, "known": 0}
    page.work.start()
    page.post("/api/start")
    until(lambda: states(page.work) == ["done"] * 3)
    items = page.get("/api/items").json()["items"]
    assert [item["name"] for item in items] == ["Bagian 1", "Bagian 2", "Bagian 1"]
    address = f"/api/items/{items[0]['id']}"
    found = page.get(address).json()
    assert found["media"] and found["rows"][0]["text"]
    assert page.get(f"{address}/srt").headers["content-disposition"].endswith("Bagian%201.srt")
    part = page.get(f"{address}/media", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    page.post("/api/results")
    assert page.shown == [page.work.store.results]
    page.post("/api/remove", json={"ids": [items[0]["id"]]})
    assert page.get(address).status_code == 404


def test_a_server_without_a_screen(make, videos):
    work = make()
    client = TestClient(create(work, 8420, None, None), base_url="http://127.0.0.1:8420")
    client.headers["X-Video-Transcript"] = "1"
    state = client.get("/api/state").json()
    assert (state["picker"], state["screen"]) == (False, False)
    assert client.get("/api/look").json()["place"][-1]["id"] == str(Path.home())

    (videos / "catatan.txt").touch()
    (videos / ".cache").mkdir()
    found = client.get("/api/look", params={"folder": str(videos)}).json()
    assert [folder["name"] for folder in found["folders"]] == ["Hari 2"]
    assert [video["name"] for video in found["videos"]] == ["Bagian 1.mp4", "Bagian 2.mp4"]
    assert found["videos"][0]["size"] > 0 and found["place"][-1] == {"id": str(videos), "name": "Liputan"}
    assert "tidak ada lagi" in client.get("/api/look", params={"folder": str(videos / "x")}).json()["detail"]

    chosen = {"folders": [found["folders"][0]["id"]], "videos": [found["videos"][0]["id"]]}
    assert client.post("/api/add", json=chosen).json() == {"added": 2, "known": 0}
    assert client.post("/api/add", json={}).status_code == 409
    work.start()
    client.post("/api/start")
    until(lambda: states(work) == ["done"] * 2)
    with zipfile.ZipFile(io.BytesIO(client.get("/api/results.zip").content)) as pack:
        assert {name for name in pack.namelist() if name.endswith(".srt")} == {"Bagian 1.srt", "Hari 2/Bagian 1.srt"}
        assert len(pack.namelist()) == 6 and pack.read("Bagian 1.txt")


def test_a_public_page_needs_the_key(make, videos):
    work = make()
    app = create(work, 8420, None, None, key="right-key", mounted=videos)
    client = TestClient(app, base_url="https://some-words.trycloudflare.com", follow_redirects=False)
    client.headers["X-Video-Transcript"] = "1"
    for refused in ("/", "/app.js", "/api/state", "/api/look", "/?key=", "/?key=wrong", "/api/state?key=right-key"):
        assert client.get(refused).status_code == 403
    assert client.post("/api/start").status_code == 403
    client.cookies.set("key", "wrong")
    assert client.get("/api/state").status_code == 403
    client.cookies.clear()

    inside = client.get("/?key=right-key")
    assert (inside.status_code, inside.headers["location"]) == (303, "/")  # the key does not stay in the address
    assert all(word in inside.headers["set-cookie"] for word in ("HttpOnly", "Secure", "SameSite=lax"))
    assert "app.js" in client.get("/").text
    state = client.get("/api/state").json()
    assert state["mounted"] is True and state["idle"] == 0
    assert client.get("/api/look").json()["place"][-1]["id"] == str(videos)
    # Another site can make the browser send the cookie, but not this header.
    assert client.post("/api/start", headers={"X-Video-Transcript": ""}).status_code == 403
    assert client.post("/api/start").status_code == 200


def test_drive_through_the_page(page):
    assert page.post("/api/drive/connect").status_code == 409
    page.post("/api/drive/client", json=CLIENT)
    state = parse_qs(urlsplit(page.post("/api/drive/connect").json()["address"]).query)["state"][0]
    assert "sudah terhubung" in page.get(f"/api/drive/callback?state={state}&code=good").text
    assert page.get("/api/drive/look?folder=root").json()["videos"][0]["name"] == "Pembukaan.mp4"
    assert page.get("/api/drive/look", params={"folder": "x' or '1"}).status_code == 404
    chosen = {"folders": [{"id": "liputan", "name": "Liputan 2026"}], "videos": ["v1"], "folder": "Drive Saya"}
    assert page.post("/api/drive/add", json=chosen).json() == {"added": 4, "known": 0}
    folders = [item["folder"] for item in page.work.items.values()]
    assert folders == ["Liputan 2026", "Liputan 2026", "Liputan 2026/Yogyakarta", "Drive Saya"]


def test_what_stops_the_app_is_said_on_the_page(make):
    class Missing(FakeEngine):
        def detect(self):
            raise Halt("Pasang Microsoft Visual C++ Redistributable")

    work = make(Missing())
    work.start()
    until(lambda: work.reason)
    assert "Visual C++" in work.state()["reason"]
