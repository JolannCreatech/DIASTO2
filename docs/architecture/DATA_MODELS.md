# Diastole² — Data Models (preliminary)

Status: **design only**. These structures are the shared vocabulary for the
server, desktop, iOS app and ESP32 player. JSON Schemas live in
`shared/schemas/`; the Python dataclasses in `server/src/diastole/config.py`
remain the implementation source of truth for the current engine.

## 1. Conventions

- `id` fields are opaque strings; prefixes are recommended but not required.
- `timestamp` is RFC 3339 UTC with milliseconds. Device-local monotonic times
  are separate fields and are never compared across devices.
- `bpm` is an integer 30–220 at the boundary; internals may use floats.
- Optional fields are omitted rather than sent as `null` unless stated.
- Version each document with `schema_version` when persisted.

## 2. Heart-rate measurement

`shared/schemas/heart_rate_sample.schema.json`

```json
{
  "schema_version": 1,
  "device_id": "dev_player_01",
  "timestamp": "2026-12-10T17:30:00.120Z",
  "monotonic_ms": 842331,
  "bpm": 142,
  "rr_intervals_ms": [422, 418, 430],
  "contact": true,
  "source": "garmin-ble",
  "quality": "good"
}
```

| Field | Type | Notes |
|---|---|---|
| `bpm` | integer 30–220 | required for a valid sample |
| `rr_intervals_ms` | integer[] | optional; standard HR service may provide them |
| `contact` | boolean | sensor-contact flag when available |
| `source` | enum | `simulated`, `manual`, `garmin-ble`, `player-relay` |
| `quality` | enum | `good`, `degraded`, `stale`, `unknown` |

The current engine's `PhysiologicalSample`/`PhysiologicalState` are the
in-process equivalents; the wire model deliberately keeps only stable,
portable fields.

## 3. Training zone and profile

`shared/schemas/training_zone.schema.json`

```json
{
  "schema_version": 1,
  "user_id": "usr_default",
  "zones": [
    {"id": "z1", "name": "Recovery", "min_bpm": 50, "max_bpm": 110, "color": "#4CC9F0"},
    {"id": "z2", "name": "Endurance", "min_bpm": 110, "max_bpm": 130, "color": "#B6FF3C"},
    {"id": "z3", "name": "Tempo", "min_bpm": 130, "max_bpm": 145, "color": "#FFD166"},
    {"id": "z4", "name": "Threshold", "min_bpm": 145, "max_bpm": 160, "color": "#FF7A45"},
    {"id": "z5", "name": "VO2 max", "min_bpm": 160, "max_bpm": 220, "color": "#FF3B5C"}
  ]
}
```

Rules:

- Zones are contiguous and non-overlapping.
- `z1.min_bpm` and `z5.max_bpm` may extend beyond the live BPM range.
- A profile references a zone set and a music policy:

```json
{
  "schema_version": 1,
  "id": "prof_default",
  "name": "Endurance — electronic",
  "zone_set_id": "zones_default",
  "adaptation": "balanced",
  "preferred_styles": ["techno", "electronic"],
  "max_tempo_bpm": 160
}
```

## 4. Training session

`shared/schemas/training_session.schema.json`

```json
{
  "schema_version": 1,
  "id": "ses_01",
  "user_id": "usr_default",
  "profile_id": "prof_default",
  "device_id": "dev_player_01",
  "started_at": "2026-12-10T17:30:00Z",
  "ended_at": "2026-12-10T18:12:31Z",
  "activity": "running",
  "source": "garmin-ble",
  "summary": {
    "duration_s": 2551,
    "bpm_min": 96,
    "bpm_max": 171,
    "bpm_avg": 138,
    "zone_seconds": {"z1": 210, "z2": 930, "z3": 780, "z4": 510, "z5": 121},
    "tracks_played": 14,
    "distance_m": 8200,
    "calories_kcal": 610
  },
  "artifacts": [
    {"kind": "audio", "path": "audio.wav", "sha256": "...", "bytes": 489000000},
    {"kind": "report", "path": "report.json", "sha256": "..."}
  ],
  "notes": ""
}
```

The current session directory already produces `audio.wav`, `score.mid`,
`composition.json`, `report.json` and `report.md`. The wire `TrainingSession`
is the index record; artifacts remain files with digests.

## 5. Music track

`shared/schemas/music_track.schema.json`

```json
{
  "schema_version": 1,
  "id": "trk_01",
  "title": "Night Drive",
  "artist": "Diastole",
  "album": "Generated",
  "duration_ms": 214000,
  "bpm": 124,
  "key": "Cm",
  "format": "wav",
  "sample_rate": 48000,
  "channels": 2,
  "sha256": "...",
  "bytes": 41000000,
  "source": "generated",
  "generated_by": {"model": "mrt2_small", "preset_id": "prs_default"},
  "created_at": "2026-12-10T17:00:00Z"
}
```

`source` is `generated`, `imported` or `reference`. Generated conditioning
renders are session artifacts, not automatically part of the user's playable
library.

## 6. Generation preset

`shared/schemas/generation_preset.schema.json`

```json
{
  "schema_version": 1,
  "id": "prs_default",
  "name": "Dark minor deep house",
  "model": "mrt2_small",
  "style_text": "dark minor-key deep house, deep analog bass, no vocals",
  "text_blend": 0.8,
  "temperature": 1.1,
  "top_k": 50,
  "cfg": {"musiccoca": 3.0, "notes": 2.0, "drums": 1.0},
  "arrangement": {
    "texture": "electronic",
    "percussion": true,
    "half_time": false,
    "form_bars": 64
  },
  "mix": {
    "heartbeat_gain": 1.05,
    "accompaniment_gain": 0.44,
    "percussion_gain": 0.95,
    "mrt2_gain": 0.26,
    "master_gain": 0.86,
    "ducking": 0.35
  }
}
```

The current style pads are code-owned in
`server/src/diastole/music/styles.py`; presets are the future persisted form.
A preset must be validated against the model's capabilities before loading.

## 7. Device state

`shared/schemas/device_state.schema.json`

```json
{
  "schema_version": 1,
  "id": "dev_player_01",
  "kind": "player",
  "name": "Diastole Player",
  "online": true,
  "paired": true,
  "battery_pct": 78,
  "charging": false,
  "firmware": "0.1.0",
  "transport": "wifi",
  "storage": {"free_bytes": 1200000000, "total_bytes": 8000000000},
  "capabilities": ["audio-playback", "ble-hr-client", "wifi-sync"],
  "last_seen": "2026-12-10T17:30:02Z"
}
```

`kind` is `player`, `phone`, `desktop` or `server`. Heart-rate straps are
represented as `kind: "heart_rate_sensor"` without storage capabilities.

## 8. User configuration

`shared/schemas/user_config.schema.json`

```json
{
  "schema_version": 1,
  "id": "usr_default",
  "display_name": "Athlete",
  "units": "metric",
  "zone_set_id": "zones_default",
  "preferred_profile_id": "prof_default",
  "devices": ["dev_player_01"],
  "privacy": {"upload_audio": false, "share_telemetry": false},
  "ui": {"theme": "dark", "language": "en"}
}
```

Secrets (Wi-Fi passwords, pairing tokens) are stored separately and never
serialized into this document.

## 9. Relationship to current Python types

| Wire model | Current Python home | Notes |
|---|---|---|
| Heart-rate sample | `sensors/base.py::PhysiologicalSample` | wire adds `device_id`, `quality`, `rr_intervals_ms` |
| Heart-rate state | `signal/processing.py::PhysiologicalState` | server-internal; map to `/heart-rate/state` |
| Musical parameters | `signal/mapping.py::MusicalParameters` | server-internal; stable fields exposed in snapshots |
| Training zone | not yet modeled | add beside `ProcessorConfig`/`MappingConfig` |
| Training session | `runtime/pipeline.py` report | report JSON is the current artifact |
| Music track | not yet modeled | library is future storage |
| Generation preset | `music/styles.py` + `config.py` | wire preset is a serialized subset |
| Device state | not yet modeled | player/desktop registry is future storage |
| User configuration | not yet modeled | future storage |

## 10. Schema evolution

1. Add fields with defaults; never repurpose an existing field.
2. Bump `schema_version` for breaking changes and keep a migration function.
3. Persisted documents are read with the version recorded in the file.
4. The server validates every boundary object before using it; clients validate
   responses defensively.
5. A round-trip test for every schema should be added when the server is
   implemented.
