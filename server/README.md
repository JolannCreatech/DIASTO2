# Diastole Server (macOS)

This package is the preserved Diastole engine and the future home of the local
macOS music server.

## Current state

The working Python package is installed as `diastole`. It still contains the
complete, tested pipeline that the desktop application uses today:

| Current module | Responsibility | Future server area |
|---|---|---|
| `diastole/generation/` | Magenta RealTime 2 streaming engine, SpectroStream prefill, mock engine | `engine/generation` |
| `diastole/audio/` | Ring buffer, real-time mixer, heartbeat/arrangement synthesis, WAV recording | `engine/audio` |
| `diastole/music/` | composition, arrangement/render, style presets, generated conditioning, timeline | `engine/adaptation` |
| `diastole/signal/` | BPM validation, smoothing, physiological state, BPM → musical mapping | `heart_rate`, `training` |
| `diastole/sensors/` | Heart-rate sensor interface and deterministic simulator | `heart_rate`, `devices` |
| `diastole/connection/` | BLE Garmin heart-rate sensor | `devices` |
| `diastole/runtime/` | Session orchestration, metrics and artifacts | `sessions` |
| `diastole/config.py` | Shared configuration, sample/frame constants, resource resolution | shared configuration |

The package paths are deliberately unchanged so every existing import, test,
model cache and asset reference keeps working. Future API, storage and session
modules can be added beside them without moving the working engine first.

## Running

From the repository root:

```bash
uv sync --extra dev
uv run diastole run --mock --no-audio     # no model, still exercises the pipeline
uv run diastole dev --no-smoke            # full test suite
```

The FastAPI/WebSocket layer, device manager and storage services are not
implemented yet. Their contracts are defined in
[`../docs/architecture/API_CONTRACTS.md`](../docs/architecture/API_CONTRACTS.md)
and [`../docs/architecture/SYSTEM_ARCHITECTURE.md`](../docs/architecture/SYSTEM_ARCHITECTURE.md).

## Tests

```bash
uv run pytest server/tests -q
```

The suite uses the mock engine and never loads the 455 MB MRT2 model.
