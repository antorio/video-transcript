"""The file and folder windows of the computer itself, for the page: python -m video_transcript.dialog folder|files

In a program of its own, because such a window wants to be the only thing its program does. Prints the paths as JSON.
"""

import json
import subprocess
import sys
from pathlib import Path

from . import Problem
from .audio import KINDS


def ask(kind: str) -> list[Path]:
    """Empty when the user closed the window without choosing."""
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    command = [sys.executable, "-X", "utf8", "-m", __name__, kind]
    run = subprocess.run(command, capture_output=True, encoding="utf-8", check=False, cwd=Path(__file__).parents[1], **hidden)
    if run.returncode:
        reason = (run.stderr.strip().splitlines() or [f"kode {run.returncode}"])[-1]
        raise Problem(f"Jendela pilihannya tidak bisa dibuka: {reason[:200]}")
    return [Path(path) for path in json.loads(run.stdout)]


def main(kind: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # or the window is blurred on a sharp screen
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # in front of the browser
    root.update()
    if kind == "folder":
        chosen = [filedialog.askdirectory(parent=root, title="Pilih folder berisi video atau audio", mustexist=True)]
    else:
        types = [("Video dan audio", " ".join(f"*{k}" for k in sorted(KINDS))), ("Semua file", "*")]
        chosen = filedialog.askopenfilenames(parent=root, title="Pilih video atau audio", filetypes=types)
    root.destroy()
    print(json.dumps([path for path in chosen if path]))


if __name__ == "__main__":
    main(sys.argv[1])
