# Testing and reproduction

## `diastole dev` (recommended)

```bash
uv run diastole dev             # pytest + 1.6 s mock smoke session
uv run diastole dev --no-smoke  # tests only
```

The smoke session uses the mock engine, no audio device, no model load and a
temporary output directory. It exercises the signal chain, scheduler, adapter,
buffers, reporting and WAV/MIDI writing without leaving files behind.

## Unit suite

```bash
uv run pytest -q          # 175 tests, ~110 s, no model load
uv run pytest --cov       # optional coverage
uv run pytest server/tests/test_composition.py -q
```

The default suite uses `-m 'not integration'` (configured in `pyproject.toml`),
so it never loads the 435 MB model or touches an audio device.

| File | Coverage |
|---|---|
| `test_processing.py` | BPM range/outlier rejection, median spike suppression, staleness, slew limit. |
| `test_mapping.py` | monotonic BPM → parameters, bounds, drum gate, subdivision. |
| `test_sensors.py` | scenarios, manual override, reset clock, status, determinism. |
| `test_timeline.py` | notes/drums, tempo map, tick conversion, atomic MIDI, scheduler continuity. |
| `test_adapter.py` | note on/off/sustain/onset tokens, drum token, style validation. |
| `test_ring_buffer.py` | wraparound, capacity, underruns, clear, fill. |
| `test_engine.py` | conditioning layout/offset/masks, mock engine determinism. |
| `test_composition.py` | seed reproducibility and cross-seed diversity, long-form/phase structure, chord coverage, strong-beat chord tones and scale conformity, per-style leap caps and breathing gaps, density/syncopation/register fingerprints, free-form ambient profile, motif returns without identical consecutive phrases, monophonic ordering, JSON safety and invalid form rejection. |
| `test_reference.py` | generated conditioning render/cache, scale-derived pitch profile, style window selection, texture/seed/launch-timbre/harmonic-rhythm cache identity, pad switches preserving the launch render and prefill path, live text-style cache repointing and token activation, `style_cache_path_for()` equivalence without mutation. |
| `test_styles.py` | the eight pad labels/prompts, ordering, distinct prompts, instrument palettes and melodic profiles, level-safe colouring, and `--style` key/label/prompt lookup. |
| `test_pipeline.py` | end-to-end mock session (WAV/MIDI/composition/JSON), one resolved seed shared by score and sensor, same-seed reproduction and cross-seed variation, `--form-bars` length, generated-conditioning report fields, cache-hit pre-warm skip, manual BPM changes, concurrent stop, hybrid mix, and model-free extreme-BPM renders proving 60/90 BPM output is bit-identical with stabilisation on/off while 40/180 BPM gain headroom. |
| `test_music_layers.py` | deterministic electronic/acoustic renders, voicings, percussion calibration, full-form pattern, half-time, composed-lead scheduling, style instrument swaps with level preservation and routing to the accompaniment/percussion buses, heartbeat timing/variation/tail, the monotonic extreme-tempo factor with its 60-90 dead zone, tighter extreme heartbeat tails, soft short-voice endings, mixer/gains/filters/noise gate, cache identity. |
| `test_cli.py` | the CLI exposes exactly `run`, `dev` and `rec`, each with working help; composed options (`--seed`, `--form-bars`, `--mode`, `--no-conditioning`) are wired into the config, the seed is resolved once and shared, and removed legacy options are absent. |
| `test_packaging.py` | resource root resolution in development, via `DIASTOLE_RESOURCE_ROOT`, and from a packaged `.app` layout. |
| `test_connection.py` | BLE payload decoding, connection factory, Garmin connect/stop lifecycle with a fake Bleak client, manual override, CLI wiring/failure, and a pipeline driven by a Garmin BPM sample. |
| `test_gui.py` | headless Qt (`QT_QPA_PLATFORM=offscreen`): pipeline live controls including heartbeat gain, live style-token swapping and preset application to the layer buses, live reset to the built-in default style (including token/palette reset and before the session starts), style isolation from all mixer gains and the heartbeat, genuine pause/resume that freezes frames/audio time/ring/recorder and resumes the same session, live sensor swapping with rollback when a new source fails to start, the `INPUT` Manual/Garmin selector (placement, successful switch, and failed-Garmin revert with an error message), eight titled pads left of the dance panel, fullscreen window construction with a single PLAY/PAUSE control (no status/connection chatter), both dance clips loading at the imported 30 fps timebase on the shared Tin Man skin, automatic alternation at each loop boundary, manual `set_animation()` selection, one shared 3D scale for both clips, real-time playback advance, BPM-driven speed at slow/normal/fast tempos, absolute-beat-clock advance without drift, smoothed tempo changes, held speed when timing is missing, pause/restart behaviour without jumps, beat-driven loop alternation and per-clip beat metadata, solid-black silhouette painting for both dances over a light magenta/cyan/yellow background with feet on the panel's bottom edge, adaptive visualizer FPS (throttles on underruns/low buffer and on expensive paint, recovers when cheap), a live `music_clock` in pipeline snapshots, and a complete mock session that streams snapshots, accepts slider changes, switches style and clears the active pad back to default. |
| `test_dance_fbx.py` | the FBX pipeline against the bundled Tin Man and Mixamo animations: static bone transforms reconstructed from extrinsic-XYZ Euler rotations must equal the cluster bind matrices, sampled animated vertices must match Blender's FBX reader, order-zero Euler inversion must round-trip, the allocation-free Euler path must match the reference, the Tin Man asset keeps its expected geometry and rig, both bundled dances are retargeted onto the shared Tin Man skin, retargeted arm directions match the source animation, planted feet stay anchored to a scaled copy of the source foot motion, the Tin Man stays within a few centimetres of the floor, and both clips still loop cleanly. |
| `test_audio_monitor.py` | the spectrum display's data source: silence, FFT/level extraction from a stereo sine, band energies, mono input and ring-buffer wraparound. |

The suite includes real 1.2 s mock pipeline sessions that assert continuous
frames, non-silence, exact WAV length, MIDI presence and report contents.

## Real-model checks

The first `run` or `rec` composes the session score, renders the conditioning
audio, embeds the MusicCoCa style windows and builds the SpectroStream prefill,
then caches everything in `.cache/`. The first build costs roughly 30 s for
encoding plus 26 s for the 650-frame prefill; later runs with the same seed load
the state in ~0.01 s. A different seed produces a new composition and therefore
new conditioning caches.

```bash
uv run diastole rec --duration 24 --bpm 70 --seed 101 --out outputs/check
uv run diastole run --duration 24 --bpm 70 --seed 101 --no-dashboard --out outputs/check_live
```

Expected in the report: peak well above 0.01, no NaN, 0 clipped samples,
0 underruns, mean inference around 25–33 ms/frame (40 ms budget), all validation
flags true, and a composed score with strong-beat chord-tone ratio 1.0 and no
identical consecutive phrases.

## Seed reproducibility check

```bash
uv run diastole rec --duration 8 --seed 42 --out outputs/seed_a
uv run diastole rec --duration 8 --seed 42 --out outputs/seed_b
uv run diastole rec --duration 8 --seed 43 --out outputs/seed_c
```

The two `composition.json` files from seed 42 are byte-identical (and the second
run reuses the prefill/style caches). Seed 43 must differ in key or notes. The
same check is enforced model-free by
`server/tests/test_composition.py::test_same_seed_reproduces_the_same_piece`
and `test_pipeline.py::test_pipeline_same_seed_reproduces_and_different_seed_varies`.

## What to verify in the report

```python
import glob, json
r = json.load(open(sorted(glob.glob("outputs/check/*/report.json"))[-1]))
print(r["latency_ms"])    # mean ~25-33 ms, p95 < 50 ms, budget 40 ms
print(r["buffer"])        # underruns 0, dropped 0
print(r["audio"])         # peak > 0.01, no NaN, clipped 0
print(r["validation"])    # all true
print(r["musical"])       # tempo/density/onset rates
print(r["prefill"])       # used, cache_hit, compute/load seconds
print(r["arrangement"])   # mode, seed, key, chords, phrases, melody metrics
print(r["arrangement"]["melody"])  # chord tones, leaps, similarity, motif returns
```

## Live manual BPM check

Type `bpm 120` in an interactive `run` session, or use `Pipeline.set_manual_bpm()`
directly. Both paths are identical. The smoothed BPM follows the new value under
the 12 BPM/s slew limit, and the mapped tempo drives the arrangement and the
heartbeat.

## Heartbeat timing check

With a fixed BPM, the heartbeat intervals equal `60 / mapped_tempo`, not
`60 / raw_bpm`. At raw BPM 70 the mapping gives tempo 75.5, so the expected
period is 0.79470 s; a verified capture measured 0.79467 s. The heartbeat is
generated from the mapped tempo and is not phase-locked to an external sensor.

## Extreme BPM stabilisation check

Raw 60-90 BPM is a strict dead zone: `extreme_tempo_factor()` returns exactly 0,
the original heartbeat bank is used, and `render_voice(fit_release=0)` leaves
every sample untouched. The end-to-end tests compare complete WAVs with
`ArrangementConfig(extreme_bpm_stabilization=False)` and `True` at raw 60 and 90
BPM and require exact equality.

Outside that zone the factor ramps smoothly to 1 by raw 40 and 180 BPM. Model-
free 8 s renders (silent engine) showed the intended effect: raw 180 RMS fell
from 0.321 to 0.262 and crest rose from 9.34 dB to 11.08 dB; raw 40 RMS fell
from 0.211 to 0.175 with fewer limiter-reduction blocks. Real-MRT2 and silent
engine renders were nearly identical, confirming the deterministic layers, not
MRT2, dominate this behaviour.

## Performance validation

The dance/audio contention work was profiled before changing code. All
measurements below are on Apple M2 (8 CPUs, MLX 0.31.1); headless Qt uses the
software rasteriser, so absolute `QPainter` times are upper bounds versus the
GPU-backed desktop widget.

Profile the two hot paths directly (no model, no device):

```bash
UV=uv
$UV run python - <<'PY'
import timeit
from diastole_desktop.ui import dance_fbx as d
snake, samba = d.load_default_clips()
for c in (snake, samba):
    t = timeit.timeit(lambda: c.pose(c.start_tick + c.duration_ticks*0.37), number=200)/200
    print(c.name, round(t*1000, 2), "ms/pose")
PY
```

Expected: ~2.9–3.0 ms/pose (was 7.4 ms before the skinning cache). A widget
`render()` at 520×430 is ~31 ms offscreen (was 50–54 ms), and the sampled
black silhouette pixels (~1068/4-px grid) and bottom-row feet are unchanged —
the visual regression tests in `test_gui.py` enforce both.

Live real-MRT2 + dance check (needs local model assets, no audio hardware): a
short harness runs `Pipeline(mock=False, use_reference=False,
audio=AudioConfig(enabled=False))` with a `DanceWidget` pushed snapshots on a
100 ms Qt timer. Verified result over a 6 s session: generation mean/p95
~28/37 ms (40 ms budget), buffer fill recovering to 0.85 after pre-roll,
**0 underruns and 0 dropped frames**, visualizer frame interval adapting down
to 100 ms under offscreen paint load. The simulated sink keeps buffering,
pacing and underrun accounting honest without touching a device. Re-run this
if the audio path or renderer changes and compare the buffer/underrun lines.

Limitations: no app-level MLX thread-count control exists on this MLX version;
GPU rasteriser timings and the real CoreAudio latency path cannot be measured
headlessly. The visualizer targets the 100 ms floor conservatively because the
offscreen software paint is expensive; on the GPU-backed desktop widget it
settles at a higher rate. Do not raise the floor or lower
`AudioConfig.block_seconds` without re-running the live check and the
extreme-BPM tests.
