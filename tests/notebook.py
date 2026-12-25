"""Runs the Colab notebook as it is, with stand-ins for what is only there on Colab: python tests/notebook.py

For Linux, where /content may be written (GitHub Actions). My Drive is an ordinary folder with one sound file, and a small
Whisper really transcribes it on the processor.
"""

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).parents[1]
SPEECH = "https://raw.githubusercontent.com/openai/whisper/v20240930/tests/jfk.flac"
MY_DRIVE = Path("/content/drive/MyDrive")
RESULTS = MY_DRIVE / "video-transcript"
ended = []


def stand_ins() -> None:
    colab, display = ModuleType("google.colab"), ModuleType("IPython.display")
    colab.drive = SimpleNamespace(mount=lambda path: print(f"Mounted at {path}"), flush_and_unmount=lambda: None)
    colab.runtime = SimpleNamespace(unassign=lambda: ended.append(True))
    display.clear_output = lambda wait: None
    display.display, display.HTML = lambda shown: print(shown[:60]), str
    sys.modules |= {"google": ModuleType("google"), "google.colab": colab}
    sys.modules |= {"IPython": ModuleType("IPython"), "IPython.display": display}


def cells(**settings) -> dict[str, str]:
    """The code of the notebook by the first word of its titles, with these settings filled in."""
    notebook = json.loads((ROOT / "notebooks/video_transcript_colab.ipynb").read_text("utf-8"))
    code = ["".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code"]
    for name, value in settings.items():
        code[0], found = re.subn(rf"^{name} = .*(?=  #@param)", f"{name} = {value!r}", code[0], flags=re.MULTILINE)
        assert found == 1, name
    return {source.split()[1].rstrip("."): source for source in code}


def answer(address: str, opener=None) -> tuple[int, str]:
    try:
        with (opener or urllib.request.build_opener()).open(address, timeout=20) as page:
            return page.status, page.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""


def main() -> None:
    stand_ins()
    (MY_DRIVE / "Liputan/Hari 1").mkdir(parents=True)
    urllib.request.urlretrieve(SPEECH, MY_DRIVE / "Liputan/Hari 1/Pidato.flac")
    (RESULTS / "data").mkdir(parents=True)
    (RESULTS / "data/daftar.json").write_text('{"settings": {"model": "small"}}')
    branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip()
    code = {"REPO": str(ROOT), "BRANCH": branch}

    print("\n##### Without the page: a folder becomes transcripts, and the runtime ends by itself")
    here = {}
    for source in list(cells(OPEN_PAGE=False, FOLDER="Liputan", LANGUAGE="English", **code).values())[:5]:
        exec(source, here)
    assert ended
    assert not here["alive"]("app")
    for kind in ("txt", "srt", "vtt"):
        assert "country" in (RESULTS / f"hasil/Liputan/Hari 1/Pidato.{kind}").read_text("utf-8")
    assert not (RESULTS / "data/model").exists()  # Drive only gets what has to stay

    print("\n##### With the page, on a new runtime: the list is still there, and only the link opens it")
    here = {}
    page = cells(OPEN_PAGE=True, **code)
    for name in ("Settings", "1", "2"):
        exec(page[name], here)
    assert here["ask"]("state")["mounted"]
    assert [item["state"] for item in here["ask"]("items")["items"]] == ["done"]
    assert here["alive"]("tunnel")
    end = time.monotonic() + 300
    while not here["link"]() and time.monotonic() < end:
        time.sleep(5)
    for address in filter(None, ("http://127.0.0.1:8420/", here["link"]().partition("?")[0])):
        assert answer(address)[0] == answer(f"{address}api/state")[0] == answer(f"{address}?key=wrong")[0] == 403
    if here["link"]():
        browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        status, text = answer(here["link"](), browser)
        assert status == 200
        assert "app.js" in text
        assert json.loads(answer(here["link"]().partition("?")[0] + "api/state", browser)[1])["mounted"]
        print("The public link works, and only with its key.")
    else:
        print("::warning::Cloudflare did not put the link online within 6 minutes, so it was not tried.")
    exec(page["5"], here)
    assert not here["alive"]("app")
    assert not here["alive"]("tunnel")


if __name__ == "__main__":
    main()
