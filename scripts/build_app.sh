#!/usr/bin/env bash
# Build dist/Diastole.app with PyInstaller. Model weights stay outside the app.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

command -v uv >/dev/null 2>&1 || {
  echo "error: uv is required to build the app" >&2
  exit 1
}

# Fail early if the external Magenta assets or reference files are missing.
"$REPO_ROOT/scripts/first_launch.sh" --check-only

DIST="$REPO_ROOT/dist"
mkdir -p "$DIST"

# The .app reads these companion folders from the directory next to it.
# Symlinks keep the model weights in the external Magenta checkout.
link_companion() {
  local name="$1"
  local src="$REPO_ROOT/$name"
  local dst="$DIST/$name"

  if [[ -L "$dst" ]]; then
    local current
    current="$(readlink "$dst")"
    if [[ "$current" == "$src" ]]; then
      return 0
    fi
    echo "error: $dst already points to $current" >&2
    exit 1
  fi
  if [[ -e "$dst" ]]; then
    echo "note: $dst already exists; leaving it untouched"
    return 0
  fi
  ln -s "$src" "$dst"
}

# The historical song/MIDI analysis files live under assets/music and are
# reached through the assets link; they are not read during a session.  The
# dance visualizer still reads 3D_assets.
link_companion assets
link_companion 3D_assets
mkdir -p "$DIST/.cache" "$DIST/outputs"

# PyInstaller is resolved only for this build command; the project lockfile and
# normal `uv run diastole ...` workflow are left untouched.
uv run --with 'pyinstaller>=6.10' pyinstaller \
  --noconfirm \
  --clean \
  --distpath "$DIST" \
  --workpath "$REPO_ROOT/build" \
  "$REPO_ROOT/packaging/Diastole.spec"

echo
echo "Built: $DIST/Diastole.app"
echo "Companion resources: $DIST/assets and $DIST/3D_assets"
echo "The MRT2 weights remain in the external Magenta checkout."
