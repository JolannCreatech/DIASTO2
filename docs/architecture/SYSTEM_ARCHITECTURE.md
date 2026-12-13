# Diastole² — System Architecture

Status: **foundation document**. The engine and desktop described as
“implemented” exist today; the server API, iOS app and ESP32 firmware are
planned components and are not implemented in this repository yet.

## 1. Product in one sentence

Diastole is a connected sports-music ecosystem that turns live heart rate into
continuously adapting music, and lets an athlete carry the same session from a
Mac at home to a dedicated player outdoors.

## 2. Components and ownership

| Component | Platform | Owns | Current state |
|---|---|---|---|
| **Diastole Server** | macOS, Python | Generation engine, Magenta RealTime 2 process, audio processing, BPM/HR analysis, training zones, adaptation policy, session lifecycle, device communication, API/WebSocket | Engine and session runtime are implemented as the `diastole` Python package; HTTP/WS server is **planned** |
| **Diastole Desktop** | macOS, PyQt5 | Server supervision, generation configuration, model management, library/preset/device management, live session visualisation, user configuration | **Implemented** as the current fullscreen console; it currently owns the pipeline in-process and will become a server client |
| **Diastole Mobile** | iOS, Swift/SwiftUI | User profile, training profiles, HR zones, library sync, playlists, device setup, history/statistics | **Planned**; project location reserved under `mobile/ios/` |
| **Diastole Player** | ESP32, C++/ESP-IDF or PlatformIO | Audio playback, local storage, BLE Garmin HR reception, Wi-Fi, display, buttons, battery, firmware update | **Planned**; structure reserved under `firmware/player/` |
| **Garmin watch** | Garmin firmware | Heart-rate sensing and standard BLE Heart Rate Service broadcast | External device; **no Connect IQ app is planned at this stage** |
| **Shared layer** | Repository documents + schemas | Wire protocols, data schemas, API contracts, device IDs, session structures | **Documented** under `shared/`; JSON Schemas added as the first contracts |

### Ownership rules

1. The **server is the only component allowed to run Magenta RealTime 2**. The
   desktop, iOS app and player never embed the model.
2. The **player owns playback and the outdoor session** when disconnected. It
   keeps a local library and can run a complete workout from its own buttons.
3. The **Garmin owns the heart-rate measurement**. It is a sensor, not a music
   controller.
4. The **desktop owns local administration** (model folder, library import,
   presets, firmware files) but sends generation commands to the server.
5. Shared schemas are the source of truth for anything crossing a process or
   device boundary. A platform may not invent a second representation of the
   same concept.

## 3. Runtime processes

### Today (single process, preserved)

```
uv run diastole run
└── Python process
    ├── sensor thread (simulated or Garmin BLE)
    ├── generation thread (MLX / MRT2)
    ├── playback thread (CoreAudio + WAV)
    └── Qt main thread (views, snapshots)
```

The desktop and engine share one process and one `Pipeline`. This is the
working product and remains the production path during the migration.

### Target (separate processes)

```
┌────────────────────┐        HTTP + WebSocket        ┌─────────────────────┐
│ Diastole Desktop   │  <──────────────────────────>  │ Diastole Server     │
│ PyQt5              │                                │ FastAPI + asyncio   │
└────────────────────┘                                │                     │
                                                      │ ┌─────────────────┐ │
┌────────────────────┐        HTTP + WebSocket        │ │ Generation      │ │
│ Diastole Mobile    │  <──────────────────────────>  │ │ worker (MLX)    │ │
│ SwiftUI            │                                │ └─────────────────┘ │
└────────────────────┘                                │ ┌─────────────────┐ │
                                                      │ │ Audio engine    │ │
┌────────────────────┐        Wi-Fi (HTTP/WS)         │ └─────────────────┘ │
│ Diastole Player    │  <──────────────────────────>  │ ┌─────────────────┐ │
│ ESP32              │                                │ │ Session manager │ │
└────────────────────┘                                │ └─────────────────┘ │
         ▲                                            └─────────────────────┘
         │ BLE Heart Rate Service (0x180D / 0x2A37)
┌────────┴───────────┐
│ Garmin watch       │
└────────────────────┘
```

The server is a headless process (optionally launched and supervised by the
desktop). The desktop can be closed without ending a running server session;
the player can continue a downloaded session without either the Mac or the
watch app.

## 4. Component responsibilities in detail

### 4.1 Diastole Server

- **Generation**: keep one MRT2 streaming state alive; translate musical
  parameters into conditioning; prefill from the generated conditioning render;
  never restart the model for each heart-rate sample. Existing implementation:
  `server/src/diastole/generation/`.
- **Audio**: ring buffer, real-time playback, heartbeat and arrangement
  synthesis, mixing/limiting, WAV capture. Existing implementation:
  `server/src/diastole/audio/` and `runtime/`.
- **Heart rate**: validate BPM, reject outliers, median/EMA smoothing, slew
  limit, staleness. Existing implementation:
  `server/src/diastole/signal/processing.py`.
- **Training**: map physiological state to training zones and to musical
  parameters (tempo, density, dynamics, intensity). Existing implementation:
  `server/src/diastole/signal/mapping.py`, extended with zone configuration.
- **Adaptation**: decide how the current zone changes the musical conditioning;
  keep changes continuous and bounded.
- **Sessions**: create/list/inspect sessions, own artifacts (`audio.wav`,
  `score.mid`, `report.json`, `report.md`), expose live state.
- **Devices**: discover/register players, Garmin straps and BLE sources, track
  connection state and battery, push firmware and library manifests.
- **API**: HTTP for commands and history, WebSocket for live state/telemetry.
- **Storage**: model registry, track library, presets, session index, device
  registry, user configuration.

### 4.2 Diastole Desktop

- Supervise the local server (start/stop/health, log tail, port and model path).
- Configure generation: model, temperature, CFG, style, arrangement, mixer.
- Manage local models, library, presets and firmware files.
- Show the live session: BPM, zone, music parameters, buffer/engine health,
  audio visualizer, dance visualizer.
- Provide the Garmin/Manual input selector and device pairing UI.
- Remain usable for configuration when the server is stopped; live controls
  require a healthy server.

Existing UI is preserved in `desktop/src/diastole_desktop/`. Its
`SessionController` is the transition seam: it will be backed by a WebSocket
client instead of an in-process `Pipeline`.

### 4.3 Diastole Mobile

- Edit the user profile and training zones; create training profiles.
- Browse/synchronise the server music library and playlists.
- Configure the player (Wi-Fi, BLE, display, firmware channel).
- Review session history and statistics.
- Act as a remote control when the Mac server is running.

The iOS app does not generate audio and does not implement MRT2.

### 4.4 Diastole Player

- Play local audio files without a phone or Mac.
- Receive Garmin heart rate as a BLE client using the standard Heart Rate
  Service and adapt a local playback session.
- Store a library and session summaries; sync when Wi-Fi is available.
- Drive display, buttons and battery management.
- Support firmware update over Wi-Fi (and USB as a recovery path).

The player may use a reduced adaptation policy (tempo/energy/playlist
selection) when the full server engine is not reachable. The exact split is a
future design decision; the protocol must allow the player to work offline.

## 5. Interaction summary

| From → To | Channel | Purpose | Status |
|---|---|---|---|
| Garmin → Server | BLE GATT Heart Rate Service | Live BPM while at the Mac | **Implemented** in `connection/garmin.py` |
| Garmin → Player | BLE GATT Heart Rate Service | Live BPM outdoors | Planned |
| Desktop → Server | HTTP + WebSocket | Configuration, commands, live state | Planned (today: in-process calls) |
| iOS → Server | HTTP + WebSocket | Profiles, library, history, remote control | Planned |
| Player → Server | Wi-Fi HTTP + WebSocket | Library sync, session upload, telemetry | Planned |
| Desktop → Player | Wi-Fi HTTP / USB mass storage | Library, firmware, configuration | Planned |
| iOS → Player | BLE (configuration service) | Pairing, Wi-Fi credentials, presets | Planned |
| Server → Player | Wi-Fi (push/pull) | Prepared session, tracks, firmware | Planned |

Detailed message sequences are in [`DATA_FLOW.md`](DATA_FLOW.md); endpoint
groups are in [`API_CONTRACTS.md`](API_CONTRACTS.md).

## 6. Local vs remote operation

| Scenario | Mac server | Desktop | Player | Garmin | Works? |
|---|---|---|---|---|---|
| Studio session at home | running | open | optional | optional | Yes (current app is the local equivalent) |
| Desktop closed, server running | running | closed | optional | optional | Planned; server is headless |
| Outdoor workout | absent | absent | standalone | required | Planned; player owns playback and adaptation |
| Phone-only review | running or absent | absent | optional | optional | Planned; history lives on server, app caches summaries |
| Offline player sync | running | optional | docked/Wi-Fi | optional | Planned; manifest + file transfer |

The player is the only component that must remain fully useful with no Mac and
no phone. The server is the only component that must remain useful with no
desktop window. The desktop is never the owner of a session that the player
needs outdoors.

## 7. Failure and degradation rules

- **Server unavailable**: desktop shows cached configuration and a clear
  offline state; iOS shows cached library/history; player keeps playing local
  content and uses its local adaptation policy.
- **Garmin unavailable**: server marks the sample stream stale, holds the last
  valid BPM for a bounded period, then falls back to the configured manual or
  simulated source. The music never stops because a strap disconnected.
- **Audio device lost**: server records silence/underruns, keeps generation
  state, and reports the device error; it does not restart the model.
- **WebSocket lost**: clients reconnect with the last known session ID and
  request a full snapshot; no command is replayed implicitly.
- **Model unavailable**: server refuses to start a real generation session and
  reports the missing model path; mock mode remains available for UI and
  integration tests.

## 8. Security and privacy boundaries

- Heart-rate and session data are personal. The server binds to the local
  network by default; remote access requires explicit configuration.
- Device pairing uses a short-lived code and per-device credentials; schemas
  reserve `device_id` and `paired_at`.
- No cloud service is required for the core loop. Cloud sync, if ever added,
  is an explicit opt-in adapter, not a dependency of local playback.

## 9. Repository mapping

| Area | Location |
|---|---|
| Preserved engine / future server | `server/src/diastole/` |
| Preserved desktop UI | `desktop/src/diastole_desktop/` |
| iOS project home | `mobile/ios/` |
| ESP32 project home | `firmware/player/` |
| Cross-platform contracts | `shared/` |
| Architecture and operational docs | `docs/` |
| Magenta models (external, symlinked) | `assets/magenta-rt-v2/` |
| Historical music analysis assets | `assets/music/` |
| Dance/3D assets | `3D_assets/` |

The existing `docs/architecture/ENGINE_ARCHITECTURE.md` remains the detailed
description of the implemented signal chain; this document describes the
ecosystem around it.
