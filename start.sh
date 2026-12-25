#!/usr/bin/env bash
# For Linux: bash start.sh. The first time it installs everything into this folder, which takes a while.
set -u
CDPATH='' cd -- "$(dirname -- "$0")" || exit 1

failed() {
  printf '\nApp tidak bisa dibuka. Penyebabnya ada di tulisan di atas.\n' >&2
  exit 1
}

if [ "$(uname -sm)" != 'Linux x86_64' ]; then
  echo 'start.sh hanya untuk Linux 64-bit (x86_64).' >&2
  failed
fi
if [ -t 1 ]; then printf '\033]0;Transkrip Video/Audio\007'; fi
export PYTHONUTF8=1 UV_CACHE_DIR="$PWD/.tools/cache" UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_PYTHON_PREFERENCE=only-managed
# Those of another Python or uv that happen to be set here.
unset VIRTUAL_ENV PYTHONHOME PYTHONPATH UV_SYSTEM_PYTHON UV_CONSTRAINT UV_BUILD_CONSTRAINT UV_PRERELEASE

if [ ! -x .tools/uv ]; then
  echo 'Menyiapkan app untuk pertama kali. Butuh internet dan beberapa menit.'
  bash scripts/get-uv.sh || failed
fi

# The NVIDIA libraries are large, so only computers with an NVIDIA card get them.
set --
if command -v nvidia-smi >/dev/null; then set -- --extra gpu; fi
.tools/uv sync --frozen --no-dev "$@" || failed
.venv/bin/python -m video_transcript || failed
