# Diastole² — API Contracts (preliminary)

Status: **design only**. No HTTP or WebSocket server is implemented in this
phase. These contracts define the boundary the server, desktop, iOS app and
player will share.

## 1. Conventions

- Base path: `/api/v1`.
- Encoding: JSON UTF-8 for control/data; binary for audio upload/download.
- Timestamps: RFC 3339 UTC strings (e.g. `2026-12-10T17:30:00Z`) plus
  monotonic device timestamps where ordering matters.
- IDs: opaque strings; prefixes are recommended (`ses_`, `trk_`, `dev_`,
  `usr_`, `prs_`, `gen_`).
- Units: BPM, milliseconds, millimetres, bytes; audio is 48 kHz stereo unless a
  track says otherwise.
- Pagination: `?limit=50&cursor=...`; responses include `next_cursor`.
- Errors use RFC 9457 `application/problem+json`:

```json
{
  "type": "https://diastole.local/problems/invalid-bpm",
  "title": "Invalid BPM",
  "status": 422,
  "detail": "bpm must be between 30 and 220",
  "instance": "/api/v1/sessions/ses_01/commands"
}
```

- Authentication: local server uses a per-install bearer token. Device pairing
  issues a separate device token. No cloud identity is required.
- Every mutating request accepts `Idempotency-Key`; the server returns the
  original result for a repeated key.
- Deprecation: additive fields are allowed in a minor version; removals require
  a new `/api/v2`.

## 2. Health and capability discovery

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | liveness, version, uptime, model state |
| `GET` | `/capabilities` | optional features, audio devices, model folders, protocol versions |
| `GET` | `/configuration` | effective server configuration (redacted secrets) |

`GET /health` response:

```json
{
  "status": "ok",
  "version": "0.2.0",
  "uptime_s": 128.4,
  "engine": {"state": "ready", "model": "mrt2_small"},
  "audio": {"state": "ready", "device": "MacBook Pro Speakers"},
  "active_sessions": 1
}
```

## 3. Generation

Owns model choice, streaming state and musical conditioning.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/generation/models` | installed models and compatibility |
| `GET` | `/generation/models/{id}` | model metadata, state files, cache status |
| `POST` | `/generation/models/{id}/load` | load/validate a model (explicit, expensive) |
| `GET` | `/generation/options` | temperature, top-k, CFG ranges/defaults |
| `POST` | `/generation/prefill` | build/validate prefill state for a generated conditioning render |
| `GET` | `/generation/prefill/{id}` | prefill cache status |
| `POST` | `/generation/preview` | short offline render (no live session) |

Example `POST /generation/preview`:

```json
{
  "model": "mrt2_small",
  "duration_s": 8,
  "bpm": 72,
  "style": "dark minor deep house",
  "preset_id": "prs_default"
}
```

Response is `202 Accepted` with a job id; the job appears under
`GET /jobs/{id}` and produces a WAV artifact.

Generation is **not** exposed as a per-frame API. The client controls a session;
the server owns the 25 Hz loop. This keeps the model state continuous.

## 4. Audio

Owns devices, mixing and recording.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/audio/devices` | output devices, sample rates, channels |
| `POST` | `/audio/devices/{id}/select` | choose the session output |
| `GET` | `/audio/state` | buffer fill, underruns, limiter, playback mode |
| `POST` | `/audio/record/start` | start WAV capture for the active session |
| `POST` | `/audio/record/stop` | stop and finalize the WAV |
| `GET` | `/audio/artifacts/{artifact_id}` | download a finished WAV |
| `GET` | `/audio/spectrum?session_id=...` | optional spectrum snapshot (or use WS) |

Audio commands are only valid for an active session; otherwise `409 Conflict`.

## 5. Heart rate

Owns live sources and sample ingestion.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/heart-rate/sources` | simulated, Garmin BLE, manual, future player relay |
| `POST` | `/heart-rate/sources/{id}/connect` | start a source |
| `POST` | `/heart-rate/sources/{id}/disconnect` | stop a source |
| `POST` | `/heart-rate/samples` | ingest an external sample (player/iOS relay) |
| `GET` | `/heart-rate/state` | last sample, valid/stale, source, quality |
| `GET` | `/heart-rate/history?session_id=...` | downsampled samples for charts |

`POST /heart-rate/samples`:

```json
{
  "device_id": "dev_player_01",
  "timestamp": "2026-12-10T17:30:00.120Z",
  "bpm": 142,
  "rr_intervals_ms": [422, 418, 430],
  "contact": true,
  "source": "garmin-ble"
}
```

The server rejects values outside 30–220, duplicate timestamps and samples older
than the configured maximum age. A rejected sample returns `422`; a stale
stream is not an error, it is reflected in `/heart-rate/state`.

## 6. Training

Owns zones, profiles and adaptation policy.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/training/zones` | zone definitions for the active user |
| `PUT` | `/training/zones` | replace zone boundaries/names |
| `GET` | `/training/profiles` | training profiles |
| `POST` | `/training/profiles` | create a profile |
| `PUT` | `/training/profiles/{id}` | update a profile |
| `DELETE` | `/training/profiles/{id}` | delete (or archive) a profile |
| `GET` | `/training/adaptation` | active policy and parameter ranges |
| `PUT` | `/training/adaptation` | choose policy (conservative/balanced/performance) |
| `POST` | `/training/zone-preview` | map a BPM to zone + musical parameters |

`POST /training/zone-preview` request/response:

```json
{"bpm": 148, "profile_id": "prof_default"}
```

```json
{
  "zone": {"id": "z4", "name": "Threshold", "min_bpm": 145, "max_bpm": 160},
  "musical": {"tempo_bpm": 126.2, "energy": 0.82, "density": 0.71,
               "dynamics": 0.86, "intensity": 0.78}
}
```

## 7. Sessions

Owns lifecycle, snapshots, commands and artifacts.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/sessions` | list sessions (filter by date, profile, device) |
| `POST` | `/sessions` | create a session (does not start it) |
| `GET` | `/sessions/{id}` | session metadata and state |
| `POST` | `/sessions/{id}/start` | start generation/playback |
| `POST` | `/sessions/{id}/pause` | pause without losing state |
| `POST` | `/sessions/{id}/resume` | resume the same state |
| `POST` | `/sessions/{id}/stop` | stop and finalize artifacts |
| `POST` | `/sessions/{id}/commands` | batched live controls |
| `GET` | `/sessions/{id}/snapshot` | latest immutable snapshot |
| `GET` | `/sessions/{id}/artifacts` | WAV/MIDI/composition/report paths and digests |
| `GET` | `/sessions/{id}/report` | JSON report |
| `DELETE` | `/sessions/{id}` | delete session and artifacts (explicit confirmation) |

Create request:

```json
{
  "profile_id": "prof_default",
  "source": "garmin-ble",
  "preset_id": "prs_default",
  "output": {"audio_device": "default", "record": true}
}
```

Command request:

```json
{"commands": [
  {"type": "set_bpm", "value": 120},
  {"type": "set_style", "value": "rock"},
  {"type": "set_gain", "target": "heartbeat", "value": 0.9}
]}
```

Every command returns an accepted value; invalid values are rejected
individually with a per-command error, not a partial silent success.

## 8. Devices

Owns registration, pairing, status and firmware metadata.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/devices` | known devices and online state |
| `POST` | `/devices/pair` | start pairing (code + expiry) |
| `POST` | `/devices/{id}/confirm` | confirm pairing code |
| `GET` | `/devices/{id}` | status, battery, firmware, storage |
| `PATCH` | `/devices/{id}` | rename, assign owner/profile |
| `POST` | `/devices/{id}/heartbeat` | player presence and telemetry |
| `GET` | `/devices/{id}/library` | manifest currently on the device |
| `POST` | `/devices/{id}/library/sync` | reconcile manifest |
| `GET` | `/devices/{id}/firmware` | available firmware |
| `POST` | `/devices/{id}/firmware` | queue an update |
| `DELETE` | `/devices/{id}` | forget a device (revokes its token) |

Device status example:

```json
{
  "id": "dev_player_01",
  "kind": "player",
  "name": "Diastole Player",
  "online": true,
  "battery_pct": 78,
  "firmware": "0.1.0",
  "storage": {"free_bytes": 1200000000, "total_bytes": 8000000000},
  "last_seen": "2026-12-10T17:30:02Z"
}
```

## 9. Configuration

Owns user-visible settings and server-side defaults.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/configuration` | effective settings |
| `PATCH` | `/configuration` | update allowed settings |
| `GET` | `/configuration/users/{id}` | user profile/preferences |
| `PUT` | `/configuration/users/{id}` | replace profile/preferences |
| `GET` | `/configuration/presets` | generation presets |
| `POST` | `/configuration/presets` | create preset |
| `PUT` | `/configuration/presets/{id}` | update preset |
| `DELETE` | `/configuration/presets/{id}` | delete preset |

Settings are grouped: `audio`, `generation`, `training`, `devices`,
`library`, `privacy`. Secrets (Wi-Fi passwords, tokens) are write-only and never
returned in responses.

## 10. Library and presets

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/library/tracks` | paginated track index |
| `POST` | `/library/import` | import a local file (server-side path/job) |
| `GET` | `/library/tracks/{id}` | metadata |
| `GET` | `/library/tracks/{id}/content` | download audio (supports Range) |
| `DELETE` | `/library/tracks/{id}` | remove from library |
| `GET` | `/library/manifest` | versioned manifest for player sync |
| `GET` | `/playlists` / `POST` | list/create playlists |
| `GET` | `/playlists/{id}` / `PUT` | read/update playlist |
| `POST` | `/playlists/{id}/items` | add/reorder tracks |

## 11. WebSocket

### Session stream

`WS /api/v1/ws/sessions/{id}`

Client → server:

```json
{"type": "subscribe", "topics": ["snapshot", "events", "heart_rate"]}
{"type": "command", "command": {"type": "set_bpm", "value": 120}}
```

Server → client frames:

```json
{"type": "snapshot", "seq": 1421, "session_id": "ses_01",
 "audio_time_s": 56.84, "state": {"bpm": 121.4, "zone": "z3",
 "tempo_bpm": 108.9, "buffer_fill": 0.85, "underruns": 0},
 "music": {"density": 0.62, "intensity": 0.58, "style": "rock"},
 "engine": {"latency_ms": 24.8, "dropped_frames": 0}}
```

```json
{"type": "event", "event": "session.started", "session_id": "ses_01"}
{"type": "event", "event": "device.connected", "device_id": "dev_player_01"}
{"type": "error", "code": "invalid_bpm", "message": "bpm must be 30..220"}
```

Rules:

- Snapshots are coalesced; a slow client gets the latest, not a backlog.
- `seq` is monotonic per session; a gap triggers a full `GET /snapshot`.
- The server sends a `hello` frame with server version and protocol version on
  connect.
- Ping/pong every 15 s; a missed pong closes the socket after 45 s.

### Device stream

`WS /api/v1/ws/devices/{id}` carries presence, battery, storage, sync progress
and firmware status. It is semantically separate from a session stream.

## 12. Endpoint ownership summary

| Group | Primary owner | Consumers |
|---|---|---|
| Generation | Server engine | Desktop, iOS (preset preview), player (prepared sessions) |
| Audio | Server audio | Desktop, iOS remote view |
| Heart rate | Server devices/training | Desktop, iOS, player relay |
| Training | Server training | Desktop, iOS |
| Sessions | Server sessions | Desktop, iOS, player upload |
| Devices | Server devices | Desktop, iOS, player |
| Configuration | Server storage | Desktop, iOS, player |
| Library | Server storage | Desktop, iOS, player |

## 13. Not implemented in this phase

There is intentionally no FastAPI app, no route module and no generated client
yet. The contracts are written first so the engine extraction, desktop client
and firmware can be developed against one stable vocabulary. When the server is
implemented, these tables become the OpenAPI source and the JSON Schemas in
`shared/schemas/` become the validation layer.
