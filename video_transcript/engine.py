"""Whisper on the NVIDIA GPU of this computer, or on its processor when there is none that works.

faster-whisper's own batch mode is not used: it drops the text behind the last time mark of a piece, and cannot try a
piece again. What is good enough is decided as in Whisper itself.
"""

import contextlib
import ctypes
import hashlib
import os
import platform
import subprocess
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import SAMPLE_RATE, Halt
from .fetch import download

# How freely Whisper may choose its words. A piece that is not good enough gets the next try, up to the last.
TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
# Fast talkers need about 9 tokens a second, times included. A piece that needs more is stuck in a loop.
TOKENS_PER_SECOND = 11
TIME = 0.02  # seconds from one time mark to the next


@dataclass(frozen=True)
class Model:
    repo: str
    revision: str
    size: int  # of model.bin, in bytes
    sha256: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class Device:
    kind: str  # "cuda" or "cpu"
    name: str
    memory: int = 0  # MB
    note: str = ""  # why it is not the GPU, when there is one


@dataclass
class Attempt:
    segments: list[dict]  # with times in seconds from the start of the piece
    good: bool
    score: float


JSON = ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json")
MODELS = {
    "large-v3": Model(
        "Systran/faster-whisper-large-v3",
        "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        3087284237,
        "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1",
        JSON,
    ),
    "large-v3-turbo": Model(
        "dropbox-dash/faster-whisper-large-v3-turbo",
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        1617884929,
        "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
        JSON,
    ),
    "small": Model(
        "Systran/faster-whisper-small",
        "536b0662742c02347bc0e980a01041f333bce120",
        483546902,
        "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        ("config.json", "tokenizer.json", "vocabulary.txt"),
    ),
    # Only for the automatic test on GitHub.
    "tiny": Model(
        "Systran/faster-whisper-tiny",
        "d90ca5fe260221311c53c58e660288d3deb8d356",
        75538270,
        "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
        ("config.json", "tokenizer.json", "vocabulary.txt"),
    ),
}


def plan(memory: int, supported: set[str]) -> tuple[str, int]:
    """The number format and how many pieces at a time for a GPU with this much memory (MB)."""
    if memory >= 7500 and "float16" in supported:
        return "float16", 16 if memory >= 11000 else 8
    # GTX 10 cards and older have no fast 16-bit numbers.
    kind = next((k for k in ("int8_float16", "int8_float32", "int8") if k in supported), "default")
    return kind, 8 if memory >= 5500 else 4


def parts(tokens: list[int], first_mark: int, length: float) -> list[tuple[float, float, list[int]]]:
    """Start, end and tokens of every stretch between time marks. Text behind the last mark runs to the end."""
    found, text, start = [], [], 0.0
    for token in tokens:
        if token < first_mark:
            text.append(token)
            continue
        time = (token - first_mark) * TIME
        if text:
            found.append((start, time, text))
            text = []
        start = time
    if text:
        found.append((start, length, text))
    # Whisper always hears 30 s: whatever starts behind the piece was made up from the silence there.
    return [(a, max(a, min(b, length)), t) for a, b, t in found if a < length - 0.05]


def limits(seconds: float, prompt: int) -> tuple[int, int]:
    """How many tokens a piece may take, and the max_length that makes the engine stop there.

    The engine counts min(max_length / 2, max_length - prompt), and says nothing when it cuts a text off.
    """
    room = min(int(seconds * TOKENS_PER_SECOND) + 16, 224, 448 - prompt)
    return room, max(2 * room, room + prompt)


def run_quietly(*command: str) -> str:
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=20, check=True, **hidden).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def nvidia_card() -> tuple[str, int] | None:
    """Name and memory (MB) of the first NVIDIA card, whether or not it can be used."""
    lines = run_quietly("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits").splitlines()
    if not lines or "," not in lines[0]:
        return None
    name, memory = lines[0].rsplit(",", 1)
    return name.strip(), int(memory) if memory.strip().isdigit() else 0


def processor() -> str:
    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return " ".join(winreg.QueryValueEx(key, "ProcessorNameString")[0].split())
    if sys.platform == "linux":
        for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
            if line.startswith("model name"):
                return " ".join(line.partition(":")[2].split())
    return platform.processor() or platform.machine()


def find_libraries() -> None:
    """Lets the engine find the NVIDIA libraries that were installed as Python packages."""
    nvidia = Path(sysconfig.get_path("platlib"), "nvidia")
    if sys.platform == "win32":
        for folder in nvidia.glob("*/bin"):
            os.add_dll_directory(str(folder))
            # The engine loads them by name only when it first needs them, and then looks here.
            os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"
    elif sys.platform == "linux":
        # Here it gets the one with that name that is open already. The second needs the first.
        for name in ("libcublasLt.so.12", "libcublas.so.12"):
            with contextlib.suppress(OSError):  # not installed without an NVIDIA card
                ctypes.CDLL(str(nvidia / "cublas" / "lib" / name), ctypes.RTLD_GLOBAL)


def is_out_of_memory(error: Exception) -> bool:
    return "out of memory" in str(error).lower()


class Engine:
    def __init__(self, data: Path):
        self.models = data / "model"
        # There while the GPU is being tried: some driver problems end the whole program, and this is what is left then.
        self.trying = data / "gpu-sedang-dicoba"
        self.device: Device | None = None
        self.loaded: str | None = None
        self.model, self.batch, self.kind = None, 1, ""

    def detect(self) -> None:
        find_libraries()
        card = nvidia_card()
        try:
            import ctranslate2
        except (ImportError, OSError) as error:
            missing = (
                "Pasang Microsoft Visual C++ Redistributable dari https://aka.ms/vs/17/release/vc_redist.x64.exe, "
                "lalu buka app ini lagi. "
            )
            raise Halt(
                f"Mesin transkripnya tidak bisa dibuka. {missing if sys.platform == 'win32' else ''}({error})"
            ) from error
        if os.environ.get("VIDEO_TRANSCRIPT_DEVICE") == "cpu":
            self.use_processor("")
            return
        try:
            count = ctranslate2.get_cuda_device_count()
        except RuntimeError:
            count = 0
        if self.trying.exists():
            name = card[0] if card else "GPU"
            self.use_processor(f"{name} membuat app ini tertutup waktu terakhir dicoba.")
        elif count:
            name, memory = card or ("NVIDIA", 0)
            self.kind, self.batch = plan(memory, ctranslate2.get_supported_compute_types("cuda"))
            self.device = Device("cuda", name, memory)
        elif card:
            self.use_processor(f"{card[0]} belum bisa dipakai. Perbarui driver NVIDIA, lalu buka app ini lagi.")
        else:
            self.use_processor("")

    def use_processor(self, note: str) -> None:
        self.device, self.kind, self.batch = Device("cpu", processor(), note=note), "int8", 4

    def try_gpu_again(self) -> None:
        self.trying.unlink(missing_ok=True)
        self.unload()
        self.detect()

    def default(self) -> str:
        """Large on a processor takes about half as long as the video; turbo is several times as fast."""
        return "large-v3" if self.device and self.device.kind == "cuda" else "large-v3-turbo"

    def fetch(self, name: str, progress) -> Path:
        model, folder = MODELS[name], self.models / name
        address = f"https://huggingface.co/{model.repo}/resolve/{model.revision}"
        weights = folder / "model.bin"
        if not weights.is_file():
            import httpx

            folder.mkdir(parents=True, exist_ok=True)
            try:
                with httpx.Client(follow_redirects=True, timeout=30) as client:
                    for file in model.files:
                        (folder / file).write_bytes(client.get(f"{address}/{file}").raise_for_status().content)
                    ready = folder / "model.unduhan"
                    download(f"{address}/model.bin", ready, model.size, progress, client=client)
            except httpx.HTTPError as error:
                raise Halt("Model Whisper tidak bisa diunduh. Cek internetnya, lalu klik Resume.") from error
            with ready.open("rb") as file:
                right = hashlib.file_digest(file, "sha256").hexdigest() == model.sha256
            if not right:
                ready.unlink()
                raise Halt("Unduhan model Whisper rusak. Klik Resume untuk mengunduh ulang.")
            ready.replace(weights)
        return folder

    def load(self, name: str, progress) -> None:
        """Afterwards either `loaded` is this model, or the GPU turned out not to work and `device` says so."""
        from faster_whisper import WhisperModel

        folder = str(self.fetch(name, progress))
        self.unload()
        if self.device.kind == "cpu":
            self.model = WhisperModel(folder, device="cpu", compute_type=self.kind, cpu_threads=os.cpu_count() or 4)
            self.loaded = name
            return
        self.trying.parent.mkdir(parents=True, exist_ok=True)
        self.trying.touch()
        try:
            self.model = WhisperModel(folder, device="cuda", compute_type=self.kind)
            # A missing library or an old driver only shows when the GPU really has something to do.
            self.transcribe([np.zeros(SAMPLE_RATE, np.float32)], "id", "", 0.0)
            self.loaded = name
        except Exception as error:
            self.model = None
            if is_out_of_memory(error):
                raise Halt("Memori GPU tidak cukup. Tutup game atau aplikasi berat lain, lalu klik Resume.") from error
            self.use_processor(f"{self.device.name} tidak bisa dipakai: {str(error)[:200]}")
        finally:
            self.trying.unlink(missing_ok=True)

    def unload(self) -> None:
        self.model = self.loaded = None

    def features(self, clips: list[np.ndarray]) -> np.ndarray:
        # Silence up to the 30 s Whisper hears, as it was trained.
        whole = 30 * SAMPLE_RATE
        return np.stack(
            [self.model.feature_extractor(np.pad(c[:whole], (0, whole - len(c[:whole]))), padding=0) for c in clips]
        )

    def language(self, clips: list[np.ndarray]) -> str:
        """The language most of these pieces are in."""
        votes: dict[str, float] = {}
        for found in self.model.model.detect_language(self.model.encode(self.features(clips))):
            token, chance = found[0]
            votes[token[2:-2]] = votes.get(token[2:-2], 0) + chance
        return max(votes, key=votes.get)

    def transcribe(self, clips: list[np.ndarray], language: str, hint: str, temperature: float) -> list[Attempt]:
        from faster_whisper.tokenizer import Tokenizer
        from faster_whisper.transcribe import get_compression_ratio, get_suppressed_tokens

        whisper = self.model
        words = Tokenizer(whisper.hf_tokenizer, True, task="transcribe", language=language)
        prompt = whisper.get_prompt(words, words.encode(" " + hint) if hint else [])
        lengths = [len(clip) / SAMPLE_RATE for clip in clips]
        room, max_length = limits(max(lengths), len(prompt))
        choose = (
            {"beam_size": 1, "num_hypotheses": 5, "sampling_topk": 0, "sampling_temperature": temperature}
            if temperature
            else {"beam_size": 5}
        )
        results = whisper.model.generate(
            whisper.encode(self.features(clips)),
            [prompt] * len(clips),
            max_length=max_length,
            return_scores=True,
            return_no_speech_prob=True,
            suppress_tokens=get_suppressed_tokens(words, [-1]),
            **choose,
        )
        attempts = []
        for result, length in zip(results, lengths, strict=True):
            tokens = result.sequences_ids[0]
            score = result.scores[0] * len(tokens) / (len(tokens) + 1)
            segments = [
                {"start": round(a, 2), "end": round(b, 2), "text": text}
                for a, b, part in parts(tokens, words.timestamp_begin, length)
                if (text := words.decode(part).strip())
            ]
            text = " ".join(s["text"] for s in segments)
            if result.no_speech_prob > 0.6 and score < -1:
                attempts.append(Attempt([], True, score))  # nobody speaks here
                continue
            loops = len(tokens) >= room or (text and get_compression_ratio(text) > 2.4)
            attempts.append(Attempt(segments, not loops and score >= -1, score - 100 if loops else score))
        return attempts
