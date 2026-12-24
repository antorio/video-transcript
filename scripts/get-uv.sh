#!/usr/bin/env bash
# Downloads uv, which installs Python and the packages, into .tools next to start.sh. Nothing else on the computer changes.
set -euo pipefail

version=0.14.0
sha256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
address="https://github.com/astral-sh/uv/releases/download/$version/uv-x86_64-unknown-linux-gnu.tar.gz"
tools="$(dirname -- "$0")/../.tools"

mkdir -p "$tools"
new="$(mktemp -d "$tools/new.XXXXXX")"
trap 'rm -rf "$new"' EXIT
if command -v curl >/dev/null; then
  curl -fsSL --retry 3 -o "$new/uv.tar.gz" "$address"
elif command -v wget >/dev/null; then
  wget -q -O "$new/uv.tar.gz" "$address"
else
  echo 'Butuh curl atau wget. Pasang salah satunya dulu.' >&2
  exit 1
fi
if ! echo "$sha256  $new/uv.tar.gz" | sha256sum -c --status; then
  echo 'The checksum of the uv download is wrong.' >&2
  exit 1
fi
tar -xzf "$new/uv.tar.gz" -C "$new" --strip-components=1
mv "$new/uv" "$tools/uv"
