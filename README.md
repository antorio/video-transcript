# Video Transcript

Transcripts of many videos at once, made with Whisper on your own Windows computer: choose a folder, files or videos from Google Drive on a page in the browser, and each video becomes a TXT, SRT and VTT file. An NVIDIA GPU is used when there is one that works, and otherwise the processor.

## Run it

Copy this folder to the computer and double-click **`start.bat`**. The page opens in the browser at `http://127.0.0.1:8420`. Keep the black window open while there is work.

- The first start installs Python and the packages into this folder (`.tools`, `.venv`), and the first video downloads the model. With an NVIDIA card that is about 4 GB in all.
- Everything stays inside this folder. To remove the app, delete it.
- Closing the app or restarting the computer loses nothing: the next start goes on with the list, and only the video it was in the middle of starts again.
- Windows does not go to sleep while there is work.

| Model | Download | |
| --- | --- | --- |
| `large-v3` | 3.1 GB | The default on a GPU |
| `large-v3-turbo` | 1.6 GB | The default on a processor, where `large-v3` may take about half as long as the video itself |
| `small` | 0.5 GB | For slow computers |

AMD cards are not used; the app then runs on the processor.

## Google Drive

The easy way: install **Google Drive for desktop**. Drive is then a disk of the computer, and *Pilih folder* can open it.

To connect the app itself, Google wants an OAuth client of your own. Once, in [Google Cloud](https://console.cloud.google.com):

1. Make a project, and enable the [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com).
2. Fill in the [consent screen](https://console.cloud.google.com/auth/overview). With Google Workspace choose **Internal**. With a private account it is **External**: add yourself as a test user, and Google asks you to sign in again every seven days.
3. Under [Clients](https://console.cloud.google.com/auth/clients), make a client of the type **Desktop app** and download its JSON.
4. In the app, choose *Google Drive* and then that file.

The app may only read. Videos are downloaded one at a time and deleted when their transcript is done. The key and the sign-in stay in `data/`; do not share that folder.

## How it works

1. **List** (`work.py`): one video after another, while the next one is made ready. A bad video is skipped; what would stop every other video too (no internet, a full disk, a GPU problem) pauses the list and says why.
2. **Sound** (`audio.py`, `speech.py`): PyAV decodes the sound, and Silero VAD finds where people speak. Neighbouring stretches are joined into pieces of at most 20 seconds.
3. **Whisper** (`engine.py`): transcribes the pieces in batches, the longest first, with the names from the page as a hint. Pieces it is not sure of are tried again together. A GPU that does not work gives way to the processor, and the page says why.
4. **Files** (`store.py`, `exports.py`): written when a video is done, without ever replacing a file that was there.

`engine.py` calls into faster-whisper and CTranslate2 below their public functions, so change their versions only together with `tests/test_model.py`.

The page is for this computer only: the app listens on `127.0.0.1` and refuses requests that come from other web sites.

## Work on it

The tests need no GPU and no model:

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

On a Mac, `uv sync` does not work (see `pyproject.toml`); install `av fastapi httpx numpy uvicorn pytest ruff` instead. `python -m tests.demo <empty folder>` runs the page with made-up videos and transcripts. GitHub Actions runs `start.bat` and Whisper tiny on Windows.
