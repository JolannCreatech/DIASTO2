#!/usr/bin/env bash
# Prepare/check the DIASTOLE runtime without downloading model weights.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

CHECK_ONLY=0

usage() {
  cat <<'USAGE'
Usage: scripts/first_launch.sh [--check-only]

  (default)     sync the development environment, relink external assets,
                then verify the Python runtime and MRT2 reference files.
  --check-only  skip uv sync; only check links, imports and model files.
USAGE
}

for arg in "$@"; do
  case "$arg" in
    --check-only) CHECK_ONLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ "$CHECK_ONLY" -eq 0 ]]; then
  command -v uv >/dev/null 2>&1 || {
    echo "error: uv is required to prepare the environment" >&2
    exit 1
  }
  uv sync --extra dev
fi

# Recreate the symlinks if needed. This never downloads or copies weights.
"$REPO_ROOT/scripts/link_assets.sh"

if [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
  PYTHON="$REPO_ROOT/.venv/bin/python"
else
  PYTHON="$(command -v python3)"
fi

"$PYTHON" - <<'PY'
from pathlib import Path
import sys

from diastole.config import (
    DEFAULT_ASSETS,
    RESOURCE_ROOT,
    ensure_magenta_home,
)
from diastole._magenta import paths

missing: list[str] = []


def require(label: str, path: Path) -> None:
    if not path.exists():
        missing.append(f"{label}: {path}")


home = ensure_magenta_home()
require("MRT2 model", paths.models_dir() / "mrt2_small" / "mrt2_small.mlxfn")
require("MRT2 state", paths.models_dir() / "mrt2_small" / "mrt2_small_state.safetensors")
require("MusicCoCa resources", paths.resources_dir() / "musiccoca")
require("SpectroStream resources", paths.spectrostream_dir())

print(f"resource root : {RESOURCE_ROOT}")
print(f"MAGENTA_HOME  : {home}")
print(f"assets        : {DEFAULT_ASSETS}")

if missing:
    print("\nMissing files:", file=sys.stderr)
    for item in missing:
        print(f"  - {item}", file=sys.stderr)
    print(
        "\nSet MAGENTA_HOME to the parent of the magenta-rt-v2 directory, or run "
        "scripts/link_assets.sh.",
        file=sys.stderr,
    )
    raise SystemExit(1)

print("\nRuntime OK: Python, PyQt/MLX imports and all model files are available.")
PY

if [[ "$CHECK_ONLY" -eq 0 ]]; then
  echo
  echo "Start a development session with: uv run diastole run"
fi
