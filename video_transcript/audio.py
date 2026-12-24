"""The sound of a video as 16 kHz mono samples. PyAV brings its own FFmpeg, so none has to be installed."""

from pathlib import Path

import av
import numpy as np

from . import SAMPLE_RATE, Problem

VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".wmv", ".flv", ".3gp"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus", ".flac", ".wma"}
KINDS = VIDEO | AUDIO

GAP = 0.2  # seconds missing between two pieces of sound that are filled with silence, so the times stay right


def frames(container, stream):
    """Skips what cannot be decoded: a damaged second should not cost the whole video."""
    found = container.decode(stream)
    while True:
        try:
            yield next(found)
        except StopIteration:
            return
        except av.error.InvalidDataError:
            continue


def decode(path: Path, progress=lambda done, total: None) -> np.ndarray:
    try:
        container = av.open(Path(path))  # not as text: that could be taken for an address or a series of pictures
    except FileNotFoundError:
        raise Problem("File-nya tidak ditemukan. Mungkin sudah dipindah, atau disk-nya belum tersambung.") from None
    except PermissionError:
        raise Problem("File-nya tidak boleh dibaca oleh akun Windows ini.") from None
    except av.error.FFmpegError:
        raise Problem("File-nya rusak, belum selesai disalin, atau formatnya tidak dikenal.") from None
    with container:
        if not container.streams.audio:
            raise Problem("Video ini tidak punya suara.")
        stream = container.streams.audio[0]
        begin = (container.start_time or 0) / av.time_base
        length = container.duration / av.time_base if container.duration else None
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        chunks, at, told = [], 0.0, 0.0
        for frame in frames(container, stream):
            if frame.time is not None:
                gap = frame.time - begin - at
                # A jump past the end of the video is a broken time, not a gap.
                if gap > GAP and at + gap <= (length or at + 60):
                    chunks.append(np.zeros(round(gap * SAMPLE_RATE), np.int16))
                    at += gap
            at += frame.samples / frame.sample_rate
            frame.pts = None
            chunks += [part.to_ndarray().reshape(-1) for part in resampler.resample(frame)]
            if length and at - told > 30:
                told = at
                progress(min(at, length), length)
        chunks += [part.to_ndarray().reshape(-1) for part in resampler.resample(None)]
    if not sum(map(len, chunks)):
        raise Problem("Suara di video ini tidak bisa dibaca.")
    return np.concatenate(chunks)


def loudness(samples: np.ndarray) -> np.ndarray:
    """What the models take: numbers between -1 and 1."""
    return samples.astype(np.float32) / 32768
