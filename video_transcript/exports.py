"""Transcripts as files: plain text with times, SRT and VTT."""

import re
import textwrap

FORMATS = ("txt", "srt", "vtt")
LINE = 42  # characters on one line of a subtitle
LINES = 2


def clock(seconds: float, mark: str = ",") -> str:
    total = round(seconds * 1000)
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    return f"{hours:02}:{minutes:02}:{rest // 1000:02}{mark}{rest % 1000:03}"


def split(start: float, end: float, text: str) -> list[tuple[float, float, str]]:
    """Cuts text that is too long for one subtitle, giving each part its share of the time by its length."""
    parts, current = [], ""
    # Sentences first, then whatever is still too long at the spaces.
    for sentence in re.split(r"(?<=[.!?…])\s+", " ".join(text.split())):
        for piece in textwrap.wrap(sentence, LINE * LINES, break_long_words=False) or []:
            if current and len(current) + 1 + len(piece) <= LINE * LINES:
                current += " " + piece
            else:
                if current:
                    parts.append(current)
                current = piece
    if current:
        parts.append(current)

    total, clock_, cues = sum(map(len, parts)), start, []
    for part in parts:
        length = (end - start) * len(part) / total
        cues.append((clock_, clock_ + length, part))
        clock_ += length
    return cues


def cues(rows: list[dict]) -> list[tuple[float, float, str]]:
    return [
        cue
        for row in rows
        for s in row["segments"]
        for cue in split(row["start"] + s["start"], row["start"] + s["end"], s["text"])
    ]


def export(kind: str, rows: list[dict]) -> str:
    """The rows of a transcript as the text of a .txt, .srt or .vtt file."""
    if kind == "txt":
        return "\n\n".join(f"[{clock(row['start'])[:8]}] {row['text']}" for row in rows if row["text"]) + "\n"

    blocks = []
    for number, (start, end, text) in enumerate(cues(rows), 1):
        body = "\n".join(textwrap.wrap(text, LINE, break_long_words=False))
        mark = "," if kind == "srt" else "."
        times = f"{clock(start, mark)} --> {clock(end, mark)}"
        blocks.append(f"{number}\n{times}\n{body}" if kind == "srt" else f"{times}\n{body}")
    return ("WEBVTT\n\n" if kind == "vtt" else "") + "\n\n".join(blocks) + "\n"
