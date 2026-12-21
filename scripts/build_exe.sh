#!/usr/bin/env bash
# Build the three Windows executables from Linux using Wine + PyInstaller.
#
#   ./scripts/build_exe.sh
#
# Requires Docker. The first run downloads a Wine/PyInstaller image (~1.5 GB)
# and a portable Windows Python 3.11 with tcl/tk (~50 MB); both are cached in
# build/wine/. Native Windows users should use scripts/build_exe.ps1 instead.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CACHE="$ROOT/build/wine"
IMAGE="${PYINSTALLER_IMAGE:-cdrx/pyinstaller-windows:python3}"
PY_URL="${WINDOWS_PYTHON_URL:-https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18+20261215-x86_64-pc-windows-msvc-install_only.tar.gz}"
DIST="$ROOT/dist"

DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  DOCKER="sudo docker"
fi

mkdir -p "$CACHE" "$DIST"

if [[ ! -x "$CACHE/python/python.exe" ]]; then
  echo "==> fetching portable Windows Python"
  curl -sSL -o "$CACHE/py.tar.gz" "$PY_URL"
  tar xzf "$CACHE/py.tar.gz" -C "$CACHE"
fi

if [[ ! -d "$CACHE/python/Lib/site-packages/PyInstaller" ]]; then
  echo "==> installing Windows dependencies under Wine (first run only)"
  $DOCKER run --rm -v "$CACHE:/winpy" -v "$ROOT/packaging:/pack" --entrypoint /bin/bash "$IMAGE" -lc \
    'wine /winpy/python/python.exe -m pip install --no-warn-script-location -r /pack/requirements-win.txt'
fi

echo "==> building executables"
$DOCKER run --rm \
  -v "$ROOT:/src" \
  -v "$CACHE:/winpy" \
  --entrypoint /bin/bash "$IMAGE" -lc '
    set -e
    cd /src
    rm -rf build/pyinstaller dist/windows
    for spec in PCAuto VirtualController TinyTask; do
      echo "--- $spec"
      wine /winpy/python/python.exe -m PyInstaller --clean --noconfirm \
        --distpath /src/dist/windows --workpath /tmp/pyi \
        /src/packaging/$spec.spec
    done
  '

echo "==> results"
ls -lh "$DIST/windows" 2>/dev/null || true
