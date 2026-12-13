# Commands

All commands run from the repository root with `uv`. There are exactly three:
`run` (live), `dev` (tests) and `rec` (short recording).

## Setup

```bash
./scripts/link_assets.sh        # symlink existing Magenta models/resources into assets/
uv sync --extra dev             # create .venv, install pinned mlx==0.31.1 etc.
uv run diastole --help
```

`scripts/link_assets.sh` never downloads or copies model files. Set
`MAGENTA_HOME` only if you want to use a different asset root; the default is
the repository's `assets/` directory. The code appends `magenta-rt-v2` itself.

## `diastole run`

Live session with the real model and audio device. Without `--duration` it runs
until `stop` is typed or the process is interrupted.

```bash
uv run diastole run
uv run diastole run --scenario workout --duration 60
uv run diastole run --bpm 120 --no-dashboard
uv run diastole run --interactive
uv run diastole run --no-audio --duration 10 --out outputs/record_only
uv run diastole run --style rock
uv run diastole run --style "acoustic folk, warm guitar"
uv run diastole run --connection garmin
uv run diastole run --connection garmin --garmin-address AA:BB:CC:DD:EE:FF
uv run diastole run --no-gui                # force the terminal dashboard
```

| Option | Meaning |
|---|---|
| `--scenario NAME` | `rest`, `gradual`, `sudden`, `workout`, `demo`, `random`, `manual` (ignored when `--connection garmin` is active) |
| `--connection simulated\|garmin` | BPM source; default `simulated` |
| `--garmin-address ADDR` | BLE address of the Garmin strap (default: `GARMIN_HEART_RATE_ADDRESS` env var or the built-in address) |
| `--bpm N` | manual BPM override at start (works with both connections) |
| `--duration N` | stop after N seconds (omit for open-ended) |
| `--mock` | model-free engine |
| `--no-audio` | record-only simulated sink |
| `--no-prefill` | skip SpectroStream state injection |
| `--no-conditioning`, `--no-reference` | skip generated MusicCoCa/prefill conditioning; masked style tokens (`--no-reference` is a compatibility alias) |
| `--no-dashboard` | plain text instead of the live dashboard |
| `--interactive` | read `bpm` / `scenario` / `status` / `stop` from stdin |
| `--gui` / `--no-gui` | force the fullscreen Qt console or the terminal dashboard (default: Qt when stdout is a TTY) |
| `--buffer S` | ring buffer seconds (default 1.6) |
| `--seed N` | session seed (default: fresh random; the same seed reproduces the score) |
| `--mode legacy\|composed\|hybrid` | probabilistic timeline / composed score only / composed score + heartbeat (default `hybrid`) |
| `--no-heartbeat` | disable the deterministic heartbeat layer |
| `--heartbeat-pattern heartbeat\|pulse\|kick` | heartbeat figure |
| `--heartbeat-lowpass HZ` | heartbeat bus low-pass cutoff (default 140; `0` disables) |
| `--heartbeat-drive X` | soft tanh saturation on the heartbeat bus (default 1.22) |
| `--heartbeat-decay X` | heartbeat decay scale (default 1.35) |
| `--heartbeat-subdivision N` | offbeat ticks per beat; `0` (default) removes the metallic tick |
| `--heartbeat-organic X` | deterministic per-beat variation, 0–0.2 (default 0.08) |
| `--heartbeat-body X` | second-harmonic weight of the thump, 0–0.45 (default 0.32) |
| `--heartbeat-gain`, `--accompaniment-gain`, `--percussion-gain`, `--mrt2-gain`, `--reference-gain`, `--master-gain` | layer gains (defaults 1.05 / 0.44 / 0.95 / 0.26 / 0 / 0.86) |
| `--ducking 0..1` | heartbeat sidechain on MRT2 and harmony (default 0.35) |
| `--duck-percussion 0..1` | extra MRT2 ducking from percussion hits (default 0.35) |
| `--texture electronic\|acoustic` | syncopated electronic groove (default) or sparse bass/pad/lead texture |
| `--no-percussion` | remove snare/clap/hats/toms |
| `--half-time` | backbeat on beat 3, heavier spacing |
| `--no-mrt2-filter` | disable the 250 Hz–6 kHz MRT2 band-pass |
| `--no-mrt2-noise-gate` | disable the MRT2 noise-floor expander |
| `--mrt2-gate-threshold-db`, `--mrt2-gate-ratio`, `--mrt2-gate-release` | expander settings (defaults −26 dBFS, 4:1, 0.15 s) |
| `--style-mode fixed\|drift\|loop` | how the MusicCoCa window advances |
| `--style TEXT` | free-form MusicCoCa style/genre prompt (e.g. `rock`, `acoustic`, `electronic`); `--text-style` is an alias. At launch the matching style also selects the melodic profile of the composed score. Without it, the built-in dark-minor deep-house prompt is used unchanged. |
| `--text-blend 0..1` | style-text blend weight (default 0.80; higher makes the style prompt dominate the generated conditioning audio) |
| `--form-bars N` | composed form length in bars (default 64; rounded to whole phrases) |
| `--temperature`, `--top-k`, `--cfg-notes`, `--cfg-musiccoca`, `--cfg-drums` | MRT2 sampling/CFG controls |
| `--model NAME` | model directory under `assets/magenta-rt-v2/models` |

### Composition and seeds

The session seed is resolved once and shared by the composer, the scheduler and
the simulated sensor. With `--seed 42`, every run produces the same key, chord
progression and lead line. Different seeds change the key/mode, progression,
motifs and rhythms. `composition.json` records the chosen key, scale, chords,
phrases, notes and musical metrics.

The default form is 64 bars. The composer lays out four- or eight-bar phrases
with statement/answer/development/return roles, keeps chord tones on strong
beats, caps leaps according to the style profile and leaves a breathing gap at
the end of each phrase. A session that outlasts the form repeats it at the live
tempo; it is not an endless through-composed piece. Style pads change the
instruments and MusicCoCa prompt live, but the composed notes remain those
chosen at launch.

### Fullscreen Qt console

`--gui` (the default in an interactive terminal) replaces the rich terminal
dashboard with `desktop/src/diastole_desktop/ui/`: a fullscreen window laid out as a
**performance pad** on the left, a **dance visualizer** in the centre, and the
control deck on the right, with every metric from the old dashboard below. The
BPM slider (30–220), `AUTO` toggle, model-temperature slider, master-gain slider
and scenario selector all act on the running session, including `BOUM // HEART`
(0–200 %) for the heartbeat thump level. The centre panel renders the Tin Man
FBX silhouette over an animated magenta/cyan/yellow wash; its two clips
alternate at each loop boundary and follow the arrangement's absolute beat
clock, with a smoothed BPM fallback when timing is unavailable. The level
meters remain real `AudioMonitor` measurements from the final mixed block, not
a canned animation.

The header has an `INPUT` selector just left of `FULLSCREEN`:

- `Manual` uses the simulated sensor, with the BPM slider as the manual drive.
- `Garmin` connects to the BLE heart-rate strap (the `--garmin-address` value,
  `GARMIN_HEART_RATE_ADDRESS`, or the built-in address) and feeds its readings
  into the same processing chain.
- Switching happens live through `Pipeline.set_sensor()`: the session keeps
  running and no pipeline is rebuilt. A failed Garmin connection leaves the
  previous source active, reverts the selector and shows the error in the
  engine panel. `--connection garmin` preselects `Garmin` and validates the
  connection before the window opens.

The eight pads are `Techno`, `Acoustic`, `Rock`, `RnB`, `Pop`, `Hip hop`, `Jazz`
and `Metal`. Clicking one (or pressing `1`–`8`) calls `Pipeline.set_style()`,
which swaps the MusicCoCa text prompt fed to MRT2 on the next frames **and**
changes the instrument palette of the deterministic accompaniment and
percussion voices: acoustic/jazz use plucked upright-style bass and softer
brushed drums, rock/metal use overdriven leads and tighter snare/clap material,
and each pad applies its own tone and drive. The swaps are level-normalised, so
a pad changes the timbre rather than the volume. New notes use the new palette
immediately; voices already ringing finish with their original instrument.
The pads still do not touch the heartbeat, the BPM mapping or any mixer gain:
the boum-boums come from the heart rate alone and their level is controlled by
`BOUM // HEART`. The composed melody is fixed when the session starts: launch
`run --style rock` to compose with the rock profile, or use a different seed.
All eight token caches are prepared at startup with a single MusicCoCa model
load; on a repeat launch every cache already exists, so the model is not loaded
again. Switching is immediate and never runs inference on the GUI thread. The
instrument change also works with `--no-conditioning` or `--mock`; only the
text-conditioning part is absent there. Clicking the active pad again
(shortcut: the same `1`–`8` key) clears it and returns the running session to the
built-in dark-minor default style. `--style rock` selects the matching pad on
launch.
The controls call `Pipeline.set_manual_bpm()`, `set_temperature()`,
`set_master_gain()`, `set_heartbeat_gain()`, `set_scenario()` and `set_style()`
directly while the session runs. The session starts automatically on launch
(the dance visualizer is already animating while the model loads), so it never
opens on a dead-looking display. The only transport
control is the `PLAY / PAUSE` button (or `Space`): pause suspends generation,
playback and recording without restarting the session, and play resumes at the
same point. Shortcuts: `1`–`8` style pads, `Space` play/pause, `F` fullscreen,
`Q` quit.

Qt snapshots are delivered with PyQt signals from a worker thread; the GUI
thread never runs inference. Closing the window stops the pipeline cleanly and
still writes the WAV/MIDI/report.

### Garmin heart-rate input

`--connection garmin` starts a BLE subscription to the standard Heart Rate
service (`00002a37-…`) and feeds each notification into the same
`PhysiologicalSample → BpmProcessor → BpmMapper` chain as the simulator. The
sensor module is `server/src/diastole/connection/garmin.py` (moved from the standalone
the original standalone script).

- First notification subscription must happen within 10 s, otherwise `run`
  exits with an error (no silent simulated fallback).
- `--bpm` and interactive `bpm <n>` still override the live reading.
- BLE disconnects are reported as invalid/stale samples; the last good BPM is
  held by the processing layer.
- The heartbeat remains generated from the mapped tempo, not phase-locked to
  individual strap beats.

## `diastole dev`

Runs the pytest suite, then a 1.6 s mock pipeline session in a temporary
directory (no model, no audio, no leftover files).

```bash
uv run diastole dev
uv run diastole dev --no-smoke
```

## `diastole rec`

Records a short segment with no audio device and no live interaction. The same
engine, heartbeat, arrangement and report are used as in `run`.

```bash
uv run diastole rec
uv run diastole rec --duration 20 --bpm 70 --out outputs/my_take
uv run diastole rec --mock --no-prefill --no-dashboard
```

| Option | Meaning |
|---|---|
| `--duration N` | segment length in seconds (default 8) |
| `--bpm N` | manual BPM override (default: rest scenario) |
| `--out DIR` | output root (default `outputs/rec`) |
| `--mock` | model-free engine |
| `--no-prefill` | cold start |
| `--no-dashboard` | plain text progress |
| `--half-time` | slower, heavier groove |
| `--seed N` | session seed (default: fresh random; the same seed reproduces the score) |

## Outputs

Each run creates `outputs/<session>/` (or under `--out`):

| File | Description |
|---|---|
| `audio.wav` | 48 kHz, 16-bit stereo recording of the mixed output. |
| `score.mid` | Type-1 SMF for the session (tempo map, notes, drums). |
| `composition.json` | Canonical generated score: seed, key/scale, chords, phrases, notes and musical metrics. |
| `report.json` | Full session measurements and per-frame time series. |
| `report.md` | Human-readable summary. |
