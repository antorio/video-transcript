"""The parts on their own: sound, names, downloads, and choosing the GPU or the processor."""

import sys
import types
from pathlib import Path

import httpx
import numpy as np
import pytest

from video_transcript import SAMPLE_RATE, Halt, Problem, audio, dialog, engine, fetch, speech
from video_transcript.engine import Device, Engine, limits, parts, plan
from video_transcript.store import Store, file_name
from video_transcript.work import check, scan

from .fakes import loud_parts, make_video


def test_the_sound_is_as_long_as_the_video(tmp_path):
    sound = audio.decode(make_video(tmp_path / "a.mp4", 12))
    assert sound.dtype == np.int16
    assert abs(len(sound) / SAMPLE_RATE - 12) < 0.2


def test_sound_that_starts_late_keeps_its_times(tmp_path):
    sound = audio.decode(make_video(tmp_path / "a.mkv", 12, late=3))
    start, _ = loud_parts(audio.loudness(sound))[0]
    assert abs(start - 3) < 0.3


def test_what_cannot_be_read_says_why(tmp_path):
    (tmp_path / "broken.mp4").write_bytes(b"not a video" * 100)
    for path, reason in (
        (make_video(tmp_path / "silent.mp4", 2, sound=False), "tidak punya suara"),
        (tmp_path / "broken.mp4", "rusak"),
        (tmp_path / "gone.mp4", "tidak ditemukan"),
    ):
        with pytest.raises(Problem, match=reason):
            audio.decode(path)


def test_pieces_are_joined_up_to_the_longest():
    assert speech.join([(0, 5), (6, 12), (13, 19), (19.5, 25), (40, 41)]) == [(0, 19), (19.5, 25), (40, 41)]


def test_text_behind_the_last_mark_is_kept():
    mark = 1000
    # <0.00> 1 2 <2.00><2.00> 3 <4.00> 4 5
    tokens = [mark, 1, 2, mark + 100, mark + 100, 3, mark + 200, 4, 5]
    assert parts(tokens, mark, 6.0) == [(0.0, 2.0, [1, 2]), (2.0, 4.0, [3]), (4.0, 6.0, [4, 5])]


def test_text_from_the_silence_behind_a_piece_is_dropped():
    assert parts([0 + 1000, 1, 1100, 1300, 2, 1400], 1000, 5.0) == [(0.0, 2.0, [1])]


@pytest.mark.parametrize("prompt", [3, 60, 230])
@pytest.mark.parametrize("seconds", [1, 5, 20, 30])
def test_the_engine_stops_where_a_piece_counts_as_a_loop(seconds, prompt):
    room, max_length = limits(seconds, prompt)
    assert max_length <= 448
    assert min(max_length // 2, max_length - prompt) == room  # as in CTranslate2's whisper.cc
    assert room >= min(seconds * 9, 218)


@pytest.mark.parametrize(
    ("memory", "supported", "expected"),
    [
        (12288, {"float16", "int8_float16"}, ("float16", 16)),
        (8192, {"float16", "int8_float16"}, ("float16", 8)),
        (6144, {"float16", "int8_float16"}, ("int8_float16", 8)),
        (4096, {"float16", "int8_float16"}, ("int8_float16", 4)),
        (8192, {"float32", "int8_float32", "int8"}, ("int8_float32", 8)),  # GTX 10
    ],
)
def test_the_plan_fits_the_memory(memory, supported, expected):
    assert plan(memory, supported) == expected


def fake_engine(monkeypatch, tmp_path, count=1, card=("NVIDIA GeForce RTX 3060", 12288), fails=None) -> Engine:
    library = types.SimpleNamespace(
        get_cuda_device_count=lambda: count, get_supported_compute_types=lambda kind: {"float16", "int8_float16"}
    )

    class Model:
        def __init__(self, folder, device, **more):
            if device == "cuda" and fails:
                raise RuntimeError(fails)

    monkeypatch.setitem(sys.modules, "ctranslate2", library)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(engine, "nvidia_card", lambda: card)
    made = Engine(tmp_path)
    monkeypatch.setattr(made, "fetch", lambda name, progress: tmp_path)
    monkeypatch.setattr(made, "transcribe", lambda *given: [])
    return made


def test_the_gpu_is_used_when_there_is_one(monkeypatch, tmp_path):
    made = fake_engine(monkeypatch, tmp_path)
    made.detect()
    assert made.device == Device("cuda", "NVIDIA GeForce RTX 3060", 12288)
    assert made.default() == "large-v3"
    made.load("large-v3", None)
    assert made.loaded == "large-v3"
    assert not made.trying.exists()


def test_the_processor_is_used_without_a_gpu(monkeypatch, tmp_path):
    made = fake_engine(monkeypatch, tmp_path, count=0, card=None)
    made.detect()
    assert (made.device.kind, made.device.note, made.default()) == ("cpu", "", "large-v3-turbo")
    made.load("large-v3-turbo", None)
    assert made.loaded == "large-v3-turbo"


def test_a_gpu_that_does_not_work_gives_way_to_the_processor(monkeypatch, tmp_path):
    old = fake_engine(monkeypatch, tmp_path, count=0)
    old.detect()
    assert old.device.kind == "cpu" and "Perbarui driver" in old.device.note

    broken = fake_engine(monkeypatch, tmp_path, fails="Library cublas64_12.dll is not found or cannot be loaded")
    broken.detect()
    broken.load("large-v3", None)
    assert broken.device.kind == "cpu" and "cublas64_12.dll" in broken.device.note
    assert broken.loaded is None and not broken.trying.exists()

    full = fake_engine(monkeypatch, tmp_path, fails="CUDA failed with error out of memory")
    full.detect()
    with pytest.raises(Halt, match="Memori GPU"):
        full.load("large-v3", None)
    assert full.device.kind == "cuda"


def test_a_gpu_that_ended_the_app_is_not_tried_by_itself(monkeypatch, tmp_path):
    made = fake_engine(monkeypatch, tmp_path)
    made.trying.touch()
    made.detect()
    assert made.device.kind == "cpu" and "tertutup" in made.device.note
    made.try_gpu_again()
    assert made.device.kind == "cuda"


def test_a_download_goes_on_where_it_stopped(tmp_path):
    whole, asked = bytes(range(256)) * 20, []

    class Cut(httpx.SyncByteStream):
        def __init__(self, data):
            self.data = data

        def __iter__(self):
            yield self.data
            raise httpx.ReadError("cut")

    def answer(request):
        at = int(request.headers.get("range", "bytes=0-")[6:-1])
        asked.append(at)
        rest = whole[at:]
        if len(asked) < 3:
            return httpx.Response(206 if at else 200, stream=Cut(rest[:1000]))
        return httpx.Response(206, content=rest)

    client = httpx.Client(transport=httpx.MockTransport(answer))
    fetch.download("https://x/y", tmp_path / "y", len(whole), client=client, wait=lambda s: None)
    assert (tmp_path / "y").read_bytes() == whole
    assert asked == [0, 1000, 2000]


def test_a_download_without_internet_stops_the_queue(tmp_path):
    def answer(request):
        raise httpx.ConnectError("offline")

    client = httpx.Client(transport=httpx.MockTransport(answer))
    with pytest.raises(Halt, match="Internet"):
        fetch.download("https://x/y", tmp_path / "y", 10, client=client, wait=lambda s: None)


def test_file_names_work_on_windows():
    assert file_name('Rapat 10:30 "final"?') == "Rapat 10-30 final"
    assert file_name("con") == "_con"
    assert file_name("..") == "_"
    assert len(file_name("x" * 300)) == 100


def test_results_never_replace_a_file(tmp_path):
    store = Store(tmp_path)
    assert store.free("Liputan/Hari 1", "Bagian 1", set()) == "Liputan/Hari 1/Bagian 1"
    assert store.free("Liputan", "Bagian 1", {"liputan/bagian 1"}) == "Liputan/Bagian 1 (2)"
    (tmp_path / "hasil").mkdir()
    (tmp_path / "hasil" / "a.srt").touch()
    assert store.free("", "a", set()) == "a (2)"


def test_a_folder_is_read_in_the_order_people_expect(tmp_path):
    for name in ("Bagian 10.mp4", "Bagian 2.MP4", "catatan.txt", "._Bagian 2.mp4", "Hari 1/x.mkv", ".cache/y.mp4"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).touch()
    assert [str(p.relative_to(tmp_path)) for p in scan(tmp_path)] == [
        "Bagian 2.MP4",
        "Bagian 10.mp4",
        str(Path("Hari 1/x.mkv")),
    ]


def test_only_known_settings_are_taken():
    assert check({"language": "xx", "model": "../..", "hint": " Budi \n Santoso ", "other": 1}) == {"hint": "Budi Santoso"}


def test_the_window_of_the_computer(tmp_path, monkeypatch):
    """The program that opens it is real; only the window is a stand-in."""
    (tmp_path / "tkinter").mkdir()
    (tmp_path / "tkinter" / "__init__.py").write_text(
        "class Tk:\n    withdraw = update = destroy = lambda self: None\n    attributes = lambda self, *given: None\n"
    )
    (tmp_path / "tkinter" / "filedialog.py").write_text(
        "askdirectory = lambda **given: ''\n"
        "def askopenfilenames(filetypes, **given):\n"
        "    assert '*.mp4' in filetypes[0][1]\n"
        "    return ('D:/Vidéo/satu.mp4', 'D:/Vidéo/日本.mkv')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert dialog.ask("files") == [Path("D:/Vidéo/satu.mp4"), Path("D:/Vidéo/日本.mkv")]
    assert dialog.ask("folder") == []  # closed without choosing
    with pytest.raises(Problem, match="IndexError|tidak bisa dibuka"):
        (tmp_path / "tkinter" / "__init__.py").write_text("raise ImportError('no window here')")
        dialog.ask("files")
