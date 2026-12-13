# Architecture

DIASTOLE has one job: keep a single MRT2 stream alive while physiological and
generated-score signals change the **conditioning** of that stream. It never
restarts the model per BPM measurement.

## Data flow

```
HeartRateSensor (4 Hz thread)
    -> PhysiologicalSample(bpm, timestamp, valid)
BpmProcessor
    -> validate -> median -> slew-limited EMA -> PhysiologicalState
BpmMapper
    -> MusicalParameters(tempo, density, activity, dynamics, intensity, ...)
┌────────────────────────── generation thread ──────────────────────────┐
│ Session seed -> Composer -> key, chords, phrases, lead + metrics      │
│ MusicalTimeline (full, written to MIDI)                               │
│   hybrid: Arranger walks the beat clock                               │
│           long-form score -> lead + harmony/bass + percussion events  │
│   legacy: TimelineScheduler on a 16th-note grid                       │
│ MRT2 conditioning timeline (pitched arrangement, lead included)       │
│   -> FrameAdapter -> style[12] + notes[128] + drum[1] at 25 Hz        │
│ MRT2Engine (persistent streaming state)                               │
│   -> 1920x2 float32 @ 48 kHz per frame -> RingBuffer                  │
└───────────────────────────────────────────────────────────────────────┘
RingBuffer -> AudioPlayer thread
    HeartbeatSynth (live BPM, low-pass + drive, cross-block tail)
    + AccompanimentSynth x2 (harmony/bass and percussion buses)
    -> LayerMixer (MRT2 band-pass, per-layer gains, dual sidechain duck,
                   limiter, clip guard)
    -> CoreAudio
    -> WavRecorder -> audio.wav (actual mixed output)
```

`MusicalTimeline` is the single source of truth for the full arrangement. The
MIDI writer and the 25 Hz adapter read the same event objects, so the score on
disk and the tensors sent to the model cannot drift apart. In `hybrid` mode a
second, reduced conditioning timeline carries the composed pitched arrangement
(bass, pads/stabs and the lead); the heartbeat and deterministic percussion are
deliberately kept away from MRT2. The composition itself is generated once at
session start from the seed: a functional progression in a chosen key, expanded
into a 64-bar form of statement/answer/development/return phrases with capped
leaps, chord tones on strong beats and breathing gaps. `--mode composed` plays
that score without the heartbeat; `--mode legacy` keeps the older probabilistic
timeline as a fallback.

## Four layers

| Layer | Implementation | Thread | Depends on inference? |
|---|---|---|---|
| A. Heartbeat | `server/src/diastole/audio/synth.py::HeartbeatSynth` | playback | no |
| B. MRT2 | `generation/engine.py` | generation | yes |
| C. Harmony/bass | `server/src/diastole/music/arranger.py` + `server/src/diastole/audio/synth.py::AccompanimentSynth` | generation schedules; playback renders | no (the playback thread keeps adding pre-rendered voices) |
| D. Percussion | `server/src/diastole/music/arranger.py` + dedicated `AccompanimentSynth` | generation schedules; playback renders | no |

The heartbeat advances an absolute beat counter from the current BPM, so it
stays exact across inference stalls and tempo changes. In the electronic
texture the heartbeat is the only low four-on-the-floor pulse in the live mix:
the percussion bus emits layered snare/clap backbeats, hats, shaker and toms
but no kick. The percussion bus is rendered separately from the harmony/bass
bus so it can be mixed and ducked independently.

## Threading and real-time behaviour

| Thread | Rate | Responsibility |
|---|---|---|
| sensor | 4 Hz (simulated) or BLE notifications (Garmin) | Acquisition; timestamps each reading. `server/src/diastole/connection/` provides both sources through the same `HeartRateSensor` interface. |
| generation | up to 25 Hz | Owns the MRT2 state, arranger/scheduler, synth voice scheduling, metrics and MIDI snapshots. |
| playback | 20 ms blocks | Drains the ring buffer, renders heartbeat + accompaniment, mixes/limits, writes the device and the WAV. Never runs inference. |
| CLI/dashboard | 5 Hz | Reads immutable snapshots, sends commands. With `--gui`, the Qt thread polls snapshots at ~10 Hz (100 ms) and sends slider/combo changes into the pipeline; it never runs inference. |

- Ring buffer capacity: **1.6 s**. Target fill 85%; pre-roll fills at least
  0.75 s (19 frames at 40 ms) before the playback thread starts.
- The generation loop yields with a short wait when the buffer is full and does
  not dump a burst of past notes after a stall.
- Underruns are faded in/out over 64 samples instead of producing a hard click.
- A slow first inference cannot create an audible startup gap because playback
  starts only after pre-roll.
- `AudioConfig.latency` (default `None`, the driver default) is passed straight
  to `sounddevice.OutputStream`. The device block stays at 20 ms (one block per
  40 ms MRT2 frame) so the mixed samples remain bit-identical; lowering the
  latency is opt-in for hosts that need it.

`AudioPlayer.mode` records the backend selected for the session
(`sounddevice` or `simulated`). It is not overwritten on stop, and
`was_audible` records whether a real output device was ever opened, so reports
describe how the session played rather than only how it ended.

## Dance visualizer

The centre panel is now an ordinary `QWidget` (`desktop/src/diastole_desktop/ui/dance.py`) embedded in the
same fullscreen `MainWindow`; there is no Blender window, renderer process or
second GUI. `desktop/src/diastole_desktop/ui/dance_fbx.py` contains a small read-only binary FBX parser that
loads the assets in place. `3D_assets/tin_man/tin_man.fbx` is the HMI character
and the only mesh donor: it supplies the surface, bone bind matrices/weights and
hierarchy. `Snake Hip Hop Dance.fbx` and `Samba Dancing.fbx` supply animation
only, even though the Snake file also carries a (now unused) Mixamo mesh. Their
`mixamorig7:*` animation bones are matched by suffix to the Tin Man's
`mixamorig:*` rig (25 bones plus an identity fallback). Each source local
rotation is treated as a rotation in the parent's frame and rewritten into the
Tin Man's Euler channels, removing the source's own `PreRotation`/`PostRotation`
and applying the donor's. The resulting world-space bone orientations match the
source, so arms and legs follow the dance even though the Tin Man is bound with
its arms down and its bones use different local axes. Euler keys are unwrapped
so linear interpolation always takes the short path. Root translation is scaled
by the leg-length ratio (the Tin Man's legs are 69 % of the source's) so the
stride matches the shorter body, and a small rotating correction cancels the
remaining pelvis-width mismatch. Both clips then reuse the Tin Man mesh and bind
matrices exactly.

World-orientation copy alone still leaves the feet skating, because the Tin Man
has shorter legs: the retargeted ankles do not land where the source's do. After
retargeting, `_lock_feet()` drives each ankle to the source ankle's world
position scaled by the same ratio, using a two-bone IK solve for thigh and shin
while preserving the source's foot world orientation. Each foot is anchored to
the donor's first pose so the loop stays seamless. The Tin Man's boots are much
deeper than the source's feet, so a swinging boot corner can dip below the
planted sole; ankle targets are raised to a median-filtered floor curve, which
keeps the panel's per-frame grounding from bobbing the whole body.

Each frame the active clip computes world-space vertices with NumPy and
`QPainter` fills the projected polygons with solid black over a light animated
magenta/cyan/yellow wash. The current pose's lowest point is pinned to the
widget's bottom edge each frame, so foot contacts stay grounded even when the
two rigs have different leg proportions. All clips share one framing span, so
the model keeps the same 3D scale when the dance switches.
No materials, textures, lights or shadows are used, and no asset is converted
or duplicated. Playback time is read from the FBX version/timecode definition:
the 7700 dance files use the FBX 7 ktime base (46_186_158_000 ktimes/s), and
their `TimeMode` 6 means the baked keys land on 30 fps frames. The clips
therefore loop in 15.27 s and 19.8 s rather than at the earlier misread 100 fps.
Skinning uses FBX order-0 Euler rotations (`Rz @ Ry @ Rx`) and the clusters'
`TransformLink` matrices as bone bind poses; their `Transform` values are the
per-bone skinning offsets, not a mesh transform. Sampled hip-hop vertices match
Blender's FBX importer to within a few micrometres when the Snake clip is loaded
with its own skin; the default clip retargets that animation onto the Tin Man.

`DanceWidget` holds both clips and switches to the next one whenever the current
loop wraps, so the panel alternates automatically. `animation_names()` lists the
clips and `set_animation()` selects one manually; the scope label follows the
active clip through the `clipChanged` signal.

Each clip carries a `beats_per_loop` value (24 for the hip-hop loop, 31 for the
Samba loop), chosen so both dances run at a comparable speed across the engine's
50–180 BPM range. `Pipeline.snapshot()` publishes a small read-only
`music_clock` with the mapped musical tempo, the arranger's absolute beat
position (heartbeat beat in legacy mode), audio time and paused state. The
visualizer consumes it through `MusicTiming`/`set_music_timing()`; `push()`
does the same for normal session snapshots. No engine type crosses into the
dance panel.

Beat increments drive the pose directly, so tempo changes follow the actual
musical timeline and cannot accumulate drift. When only BPM is available, the
target speed (`clip duration × BPM / (60 × beats_per_loop)`) is EMA-smoothed; if
timing disappears, the last good speed is held instead of freezing. A paused
transport holds the current pose, a restarted beat clock re-anchors without a
jump, and loop wraps still alternate clips. `set_phase()`, `set_speed()` and
`set_beats_per_loop()` remain extension points for future features.

## Real-time performance and adaptive visualizer

The dance panel is deliberately secondary to audio. Profiling on Apple M2
(8 CPUs, MLX 0.31.1) with real `mrt2_small` inference and a headless Qt dance
widget established where the time actually goes before any code changed:

| Path | Before | After |
|---|---|---|
| `DanceClip.pose()` (skinning) | 7.4 ms/call, ~2030 NumPy allocations | 2.9–3.0 ms/call |
| Full widget paint (offscreen software raster) | 50–54 ms | 31 ms; ~29 ms for the Tin Man half-mesh |
| `QPolygonF`/`QPointF` construction | 34.3 ms/frame (~86 600 Qt objects) | none (single path) |
| Effective visualizer rate | ~19 fps | adapts; 30 fps when cheap, ≥10 fps under load |
| Real MRT2 `step()` | 24.6 ms mean / 25.8 ms p95 (40 ms budget) | unchanged |
| Live real MRT2 + dance | — | **0 underruns, 0 dropped frames**, buffer held at 0.85 |

What was measured, not assumed:

- **MLX inference is the dominant steady load** (~24–25 ms every 40 ms frame,
  ~62 % duty). There is no app-level thread-count setting; the observed 16
  threads are MLX/Metal internals, and MLX 0.31 exposes no thread-pool API.
  Forcing CPU inference was slower and is not output-preserving, so the model,
  generation algorithm and sound were left untouched.
- **Locks and snapshot FFT are not bottlenecks.** Ring/metrics/monitor lock
  waits stayed under 0.03 ms; the 1024-point FFT in `AudioMonitor.snapshot()`
  costs 0.6–2.1 ms. Raising the Qt snapshot poll from 60 ms to 100 ms cut this
  main-thread work roughly 40 % with no visible UI change.
- **Playback is the real underrun risk**: a Python thread with blocking
  `sounddevice.write()` in 20 ms blocks. The 1.6 s ring and 85 % target fill
  already absorb inference spikes (one 80 ms frame was observed without any
  underrun). The mixer produces bit-identical output for 20 ms and 40 ms
  device blocks, so block size and latency are configurable rather than
  blindly increased; `block_seconds` stays at 0.02 because 0.04 perturbs the
  limiter statistics that the extreme-BPM tests pin.

Dance-side optimizations, all confined to the measured hot paths:

- `desktop/src/diastole_desktop/ui/dance_fbx.py` caches every static datum at load (`_ClipCache` /
  `_ModelStatic` / `_SkinSlot`): pre/post/scale matrices, world hierarchy,
  inverse-bind matrices and the constant homogeneous vertex block. Per frame it
  builds worlds with direct Euler math (`_euler_into`), batches bone-delta
  matrix products, skips zero-weight slots (87 % of vertices have one
  influence) and computes in float32. Tests assert the fast Euler path matches
  the reference and animation still matches Blender's importer.
- `desktop/src/diastole_desktop/ui/dance.py` replaces thousands of `drawPolygon` calls and Qt point objects
  with one `QPainterPath`. Polygon winding is normalised before a winding-fill
  union — without it the mixed-winding faces cancel and the silhouette
  disappears. The Tin Man's closed ~41 k-polygon mesh projects front and back
  faces onto the same silhouette, so only the larger winding half is drawn:
  that halves the subpaths with pixel-identical results for both dances.
  Antialiasing is disabled for the silhouette only (the background keeps it): a
  large antialiased subpath fill alone cost ~40 ms offscreen versus ~4 ms
  without.
- `DanceWidget` now adapts: `frame_interval` lives in 33–100 ms. Underruns or a
  buffer fraction below 0.25 force the 100 ms floor for ~3 s; paint cost above
  14 ms ratchets the interval up in 10 ms steps and cheap frames let it recover
  in 5 ms steps. Hidden/minimized widgets skip `update()` and redundant
  beat-sync repaints were removed. The music pipeline never reads visualizer
  state; the dependency is one-way only.

The integrated PyQt/QPainter architecture was kept. A GPU renderer
(`QOpenGLWidget`, instanced triangles) could theoretically cut paint below
10 ms, but it adds an OpenGL context/state path that competes with MLX for the
same GPU and cannot be validated in the headless test environment; a separate
process or Web/Three.js renderer would multiply integration cost for no
feature gain. With the measured fixes the widget fits the frame budget and
audio stays glitch-free, so the simpler single-window design remains the right
trade-off. Remaining limitations and reproduction steps are in
`docs/software/TESTING.md`.

## MRT2 integration

`generation/engine.py` wraps the exported `.mlxfn` directly through MLX:

- Arguments: `[cond, temperature, top_k, cfg_musiccoca, cfg_notes, cfg_drums,
  neg_musiccoca, neg_notes, forced_tokens, *state]`.
- Conditioning width 141 = 12 MusicCoCa style tokens + 128 note tokens + 1 drum
  token. Raw mask is `-1`; the export offset is `+7`.
- Each call returns audio plus the next 165 state arrays; the engine keeps them,
  so generation is one continuous stream.
- The cold model emits a silent first frame. When no prefill is installed the
  pipeline performs one fully masked priming step and discards that frame.
- `mrt2_small` is used because it fits 8 GB and runs well inside the 40 ms frame
  budget. `MockEngine` provides a deterministic model-free path for tests.

### SpectroStream prefill

MRT2's Python API does not expose audio continuation, but the exported function
accepts `forced_tokens`. The engine implements the same mechanism as the C++
runtime's `prefill_state`:

1. Encode a 28 s excerpt of the generated conditioning render (by default from
   15 s) with `spectrostream_encoder.mlxfn` at 25 Hz -> `(650, 12)` RVQ codes.
2. Make each forced code unique across the 12 codebooks with
   `raw + k*1024 + 6`, shape `(1, 1, 12)`.
3. Run 649 forced frames through the transformer, then inject the last frame
   into the state slot that represents the previous frame.
4. Cache the 165-array state as `.cache/prefill_state_<model>_<digest>.safetensors`
   with a JSON sidecar recording the original compute time.

A cold start and a prefilled start produce materially different audio (earlier
comparison: correlation 0.011, peak 0.816 vs 0.434), confirming that the
generated excerpt changes generation rather than merely playing alongside it.

### Generated conditioning

- The conditioning source is a **deterministic offline render of the session
  composition**, cached under `.cache/reference/`. No recording or MIDI file is
  read at session time. The render starts from bar 1 so the prefill and style
  windows follow the same material the arranger plays.
- `--texture electronic` (default) renders the composed form with the shared
  electronic pattern (deep and punch bass, offbeat stabs, sub pad, arpeggio,
  shimmer, and layered snare/clap/hats/shaker/toms, plus a four-on-the-floor
  kick for the conditioning render only). `--texture acoustic` renders a sparse
  bass/pad/lead version. Texture, percussion flag, half-time flag, composition
  digest and render version are part of the render, style-token and prefill
  cache identities, so the model always hears the same genre as the live
  arrangement and a new seed produces new caches.
- MusicCoCa embeds 10 s windows with a 5 s hop across that render, producing 10
  style windows of 12 RVQ tokens; the active window advances with session time
  (`fixed`, `drift` or `loop` modes). A text embedding can be blended in before
  tokenisation (`--style`, `--text-blend`) so the model is nudged toward
  "punchy electronic house, syncopated percussion, prominent snare backbeat,
  deep analog bass, arpeggiated synths, dark atmospheric pads, driving,
  instrumental, no vocals, no acoustic guitar".
- The prefill excerpt is taken from the same render, so the transformer state
  continues the intended texture rather than a vocal recording or a historical
  arrangement.
- The pitch-class profile for the legacy note scheduler is derived from the
  composed scale and register (`PitchProfile.from_scale`), not from a MIDI
  transcription.
- The historical *If I Only Had a Heart* MP3 and Basic Pitch transcription stay
  in `assets/music/` for offline analysis and comparison. They are never read by
  the runtime.

### Mixing and atmosphere

`LayerMixer` applies, in order:

1. a stateful 2nd-order high-pass at **250 Hz** and low-pass at **6 kHz** to
   the MRT2 layer, so it cannot fight the heartbeat/bass or add brittle highs;
2. a soft downward expander on the MRT2 bus (threshold −26 dBFS, 4:1,
   0.15 s release). Diagnostics showed MRT2 was the source of the continuous
   background bed between events; the expander attenuates that bed while leaving
   the active atmosphere untouched;
3. smoothed per-layer gains (default heartbeat 1.05, harmony/bass 0.44,
   percussion 0.95, MRT2 0.26, master 0.86);
4. a heartbeat-triggered sidechain duck on MRT2/harmony (depth 0.35, 8 ms
   attack-like envelope, 220 ms release) plus an extra percussion-triggered
   duck on MRT2 only (depth 0.35, faster release). The percussion bus itself is
   never ducked, so the backbeat stays punchy;
5. an instant-attack / smooth-release limiter at 0.94 and a hard clip guard.

The heartbeat itself is shaped in `HeartbeatSynth`: a 72→36 Hz lub and 60→32 Hz
dub, four deterministic per-beat variants, a low-passed noise transient, a
longer decay, a second-harmonic "body" term that adds presence without lowering
the 140 Hz low-pass, no offbeat tick by default, and soft tanh saturation on the
summed thump bus. Percussion voices are peak-calibrated per kind so no single
drum can dominate the limiter.

## Session artifacts

Every session directory contains:

| File | Contents |
|---|---|
| `audio.wav` | 16-bit stereo 48 kHz recording of the **mixed** output (playback thread). |
| `score.mid` | Type-1 SMF with tempo map, notes and drums; atomically rewritten every 2 audio seconds and at shutdown. |
| `composition.json` | Canonical generated score: seed, key/scale, chords, phrases, notes and musical metrics. |
| `report.json` | Configuration, measurements, validation and per-frame time series. |
| `report.md` | Human-readable summary of the same report. |

## Shutdown

`Pipeline.stop()` stops the generation loop, joins it, stops playback (draining
the ring and recording the tail because `AudioConfig.drain_on_stop=True`), stops
the sensor, closes the WAV, writes the final MIDI and both reports. Ctrl-C
follows the same path.
