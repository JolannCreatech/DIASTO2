# Diastole² — Data Flows

Status legend:

- **Implemented** — exists in the current repository and is exercised by tests.
- **Transitional** — exists in-process today; the boundary will move to the
  server without changing the data contract.
- **Planned** — contract is defined here; no implementation yet.

## 1. Current (implemented) flow

```
Session seed ──► Composer ── key, chords, phrases, lead notes
        │                     (feeds the arranger below)
        ▼
Garmin strap or simulator
        │ BLE notification / 4 Hz sample
        ▼
HeartRateSensor ── PhysiologicalSample(bpm, timestamp, valid, source)
        │
        ▼
BpmProcessor ── validate → median → slew-limited EMA → PhysiologicalState
        │
        ▼
BpmMapper ── MusicalParameters(tempo, density, activity, dynamics, intensity)
        │
        ├──► Arranger (composed score on the live tempo) ── notes + drums + MIDI snapshot
        │
        ▼
FrameAdapter ── style[12] + notes[128] + drum[1] at 25 Hz
        │
        ▼
MRT2Engine (persistent MLX state) ── 1920×2 float32 @ 48 kHz per frame
        │
        ▼
RingBuffer (1.6 s) ── AudioPlayer + HeartbeatSynth + AccompanimentSynth
        │
        ▼
LayerMixer ── CoreAudio + WAV recorder + metrics/report
```

Artifacts per session: `audio.wav`, `score.mid`, `composition.json`,
`report.json`, `report.md`.

The current desktop calls this pipeline in-process:
`SessionController → Pipeline → engine/audio`. The Garmin BLE client lives in
`server/src/diastole/connection/garmin.py`; it is a Mac-side BLE client today,
not an ESP32 client.

## 2. Garmin → ESP32 over BLE (planned)

Purpose: outdoor heart-rate source for the player.

```
Garmin watch
  advertises Heart Rate Service 0x180D
        │
        ▼
ESP32 BLE client
  1. scan for 0x180D
  2. connect
  3. subscribe to 0x2A37
  4. parse flags + uint8/uint16 BPM
  5. maintain last sample + quality/staleness
        │
        ▼
Player heart-rate state ──► local adaptation / session record
```

Contract:

- Service UUID `0x180D`, characteristic `0x2A37`.
- Payload flags bit 0 selects 8-bit (`data[1]`) or 16-bit little-endian
  (`data[1:3]`) BPM; bit 1/2 add sensor-contact and energy-expended fields,
  which the player may ignore.
- Valid range is 30–220 BPM (same as the current server processor).
- Retry with backoff; do not block audio playback while reconnecting.
- Store a sample as `HeartRateSample` (see `shared/schemas/heart_rate_sample.schema.json`)
  with `source: "garmin-ble"`, `device_id` and a monotonic timestamp.

The player must work with any device that exposes the standard service; Garmin
is the initial validated source. No Garmin Connect IQ application is needed.

## 3. ESP32 → Mac Server over Wi-Fi (planned)

Purpose: sync sessions, library and telemetry; optionally stream a live session
to the Mac.

```
Player boots / joins Wi-Fi
        │
        ├── GET  /api/v1/devices/me
        ├── POST /api/v1/devices/{id}/heartbeat
        ├── GET  /api/v1/library/manifest?since=...
        ├── GET  /api/v1/library/tracks/{track_id}/content
        └── POST /api/v1/sessions (finished outdoor session)
        │
        ▼
Server stores session summary + artifacts, returns new manifest version
```

Live mode (optional):

```
Player ── WS /api/v1/ws/devices/{id} ──► Server
        ◄── session.state, adaptation commands, library changes
```

Rules:

- The player buffers a session locally if the server is unreachable and retries
  with an idempotency key.
- Audio files are transferred as opaque bytes with a SHA-256 digest; the
  manifest is authoritative for what the player should keep.
- The player never uploads raw continuous audio unless the user enables it;
  default is a session summary plus optional user-selected recording.

## 4. Server → Desktop over HTTP/WebSocket (transitional → planned)

Today:

```
Qt view ── signal/slot ──► SessionController ── direct method call ──► Pipeline
Qt view ◄── snapshotReady(dict) ── 100 ms timer ── Pipeline.snapshot()
```

Target:

```
Desktop ── GET  /api/v1/health
        ── GET  /api/v1/configuration
        ── POST /api/v1/sessions
        ── POST /api/v1/sessions/{id}/commands
        ── GET  /api/v1/sessions/{id}/report
        ── WS   /api/v1/ws/sessions/{id}
        ◄── snapshot / event frames at 5–20 Hz
```

The snapshot payload keeps the shape the widgets already consume (BPM, zone,
tempo, gains, buffer, engine latency, style, playback state). The desktop
controller maps server frames to the same Qt signals, so views are not
rewritten.

Commands are explicit and idempotent where possible: `start`, `pause`,
`resume`, `stop`, `set_bpm`, `set_style`, `set_temperature`, `set_gain`,
`set_scenario`. The server validates ranges and returns the accepted value; the
desktop never assumes a command succeeded.

## 5. iOS → Server over HTTP/WebSocket (planned)

```
iOS app
  ├── GET/PUT /api/v1/users/{id}/profile
  ├── GET/PUT /api/v1/users/{id}/zones
  ├── GET     /api/v1/library
  ├── POST    /api/v1/playlists
  ├── GET     /api/v1/sessions?from=...&to=...
  ├── GET     /api/v1/devices
  └── WS      /api/v1/ws/sessions/{id}       (remote view)
```

The app is a client: it does not run MRT2 and does not own the session clock.
Session history is cached locally for offline reading, with server time as the
canonical timestamp.

## 6. iOS → ESP32 over BLE (planned)

Purpose: configure the player without a Mac.

```
iOS central ── BLE configuration service ──► ESP32 peripheral
  1. discover player
  2. pair with a code shown on the player display
  3. write Wi-Fi credentials (encrypted)
  4. write user/zone profile and sync preferences
  5. trigger library sync / firmware update
```

This is a **configuration and control** channel, not audio streaming. The
player remains the BLE central for the Garmin heart-rate service; a device can
be central on one connection and peripheral on another. Audio for workouts is
stored locally, not streamed over BLE.

## 7. Desktop → ESP32 over Wi-Fi / USB (planned)

```
Desktop
  ├── Wi-Fi: POST /api/v1/devices/{id}/library/sync
  ├── Wi-Fi: POST /api/v1/devices/{id}/firmware
  ├── Wi-Fi: GET  /api/v1/devices/{id}/status
  └── USB:   mount as mass storage, copy /MUSIC, /PRESETS, /FIRMWARE
```

USB is the recovery path: even if Wi-Fi credentials are wrong, the player
appears as a removable volume with a documented directory layout. The desktop
validates file digests before offering a sync.

## 8. Timing and consistency rules

| Data | Clock | Consistency rule |
|---|---|---|
| Heart-rate sample | device monotonic + UTC capture time | server/player deduplicates by `(device_id, timestamp)` |
| Musical parameters | derived, no clock | recomputed from the latest physiological state |
| Session timeline | server session clock | audio time is authoritative; wall time is metadata |
| Library manifest | server version counter | player applies a manifest atomically after all digests verify |
| Session upload | client idempotency key | duplicate uploads return the existing session |

## 9. What is deliberately not in this phase

- No cloud service, account system or remote streaming.
- No audio over BLE.
- No Garmin Connect IQ app.
- No server implementation yet; no iOS or ESP32 code yet.
