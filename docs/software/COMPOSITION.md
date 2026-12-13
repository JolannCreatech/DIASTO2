# Original composition and validation

DIASTOLE no longer reads the historical *If I Only Had a Heart* MIDI or MP3 at
runtime. Each session composes an original score from its seed, renders that
score as MRT2 conditioning audio, and keeps the rest of the engine unchanged:
the same real-time pipeline, heartbeat, mixer, desktop console, dance visualizer
and WAV/MIDI/report exports.

## Seeded composition

`server/src/diastole/music/composition.py` exposes:

```python
compose(seed=42, style="deep_house", bpm=70.0, form_bars=64)
```

The pipeline resolves one seed before anything else and reuses it for the
composition, the simulated sensor and the legacy scheduler. The same seed
reproduces the same key, chords, notes, metrics and `composition.json`; a
different seed changes the piece.

What the composer chooses:

- **Key and mode** from the seed and the style's mode (major, minor or dorian).
- **A functional progression** from a per-style template: tonic, subdominant,
  dominant and colour chords with 7ths, 9ths or altered dominants. Chords are
  bar-level and always cover the form without gaps.
- **Three motifs** built from a seeded contour and rhythm cell.
- **A phrase schedule** with statement, answer, development, return, contrast,
  climax and release roles. Transformations include sequence, inversion,
  ornamentation, fragmentation, augmentation and sparse release.
- **Pitches** with chord tones on strong beats, scale/chord tones on weak beats,
  contour targeting, capped leaps, repeated-note avoidance and register shifts.
- **Rhythm** with style-specific density and syncopation, rests, a breathing gap
  of at least half a beat at the end of every phrase, and monophonic note
  trimming so lead notes never overlap.
- **Measurable constraints** written into `composition.json` and `report.json`:
  chord-tone ratio, scale conformity, interval statistics, phrase similarity,
  identical consecutive phrases, motif returns, rhythm-cell diversity, register
  range and rest bars.

The default form is 64 bars, laid out in four- or eight-bar phrases depending on
the style. A session longer than the form repeats it at the live tempo.

## Style profiles

The eight performance pads keep their instruments and MusicCoCa prompts, and
each also has a `MelodicProfile` that shapes the composed lead. Free-form
"ambient/cinematic" text gets a spacious profile without adding a ninth pad.

Values below are means over seeds 1–5 for a 64-bar form (the last two rows are
the built-in default and the free-form spacious profile).

| Style | Phrase bars | Notes/bar | Syncopation | Rest bars | Leap cap | Register |
|---|---:|---:|---:|---:|---:|---:|
| Techno | 4 | 2.34 | 0.62 | 8.2 | 5 | 60–79 |
| Acoustic | 8 | 1.36 | 0.31 | 17.0 | 9 | 57–81 |
| Rock | 4 | 1.79 | 0.36 | 6.2 | 7 | 57–79 |
| RnB | 8 | 1.64 | 0.58 | 15.6 | 7 | 60–84 |
| Pop | 8 | 1.80 | 0.50 | 13.6 | 7 | 60–84 |
| Hip hop | 4 | 1.39 | 0.51 | 8.8 | 7 | 55–79 |
| Jazz | 8 | 2.31 | 0.64 | 12.0 | 12 | 58–86 |
| Metal | 4 | 2.73 | 0.52 | 3.0 | 5 | 55–79 |
| Default | 8 | 1.85 | 0.61 | 11.2 | 6 | 60–81 |
| Spacious (free-form) | 8 | 0.90 | 0.31 | 29.6 | 10 | 60–86 |

The pads change instruments and the MusicCoCa prompt live, but the composed
notes stay fixed for the session. To compose with another profile, launch with
`--style` or use a different `--seed`.

## MRT2 integration

- `Composition.material` produces the canonical `LoopMaterial`; the `Arranger`
  schedules it against the live BPM clock and the renderer produces the offline
  conditioning audio from the same object.
- The conditioning render is written to `.cache/reference/` and keyed by the
  composition digest plus texture, percussion, half-time and render version.
- MusicCoCa embeds ten style windows from that render; SpectroStream prefill
  encodes a 28 s excerpt. Both caches are keyed by the same composition identity,
  including the arrangement texture/flags, the harmonic rhythm and the launch
  style's instrument timbre. A pad click after launch relabels the MusicCoCa
  text embedding without re-rendering the fixed conditioning audio.
- `PitchProfile.from_scale()` derives the legacy scheduler's pitch profile from
  the composed scale and register.
- On a repeat launch all eight style caches already exist, so `_prewarm_style_caches()`
  skips loading MusicCoCa entirely. Composition, cache lookup and note
  generation happen before playback/mixing; the audio callback still only drains
  buffers and renders pre-scheduled voices.

## Automated validation

On 2026-12-13, `uv run pytest -q` reported **175 passed in 99.37 s** with no
model load. The composition-specific coverage:

- `test_composition.py`: same-seed equality, cross-seed key/melody diversity,
  chord coverage, chord tones on strong beats, scale conformity, per-style leap
  caps and breathing gaps, density/syncopation/register fingerprints, motif
  returns without identical consecutive phrases, monophonic ordering and JSON
  safety.
- `test_reference.py`: generated render/cache identity, scale-derived pitch
  profile, style-window selection, texture/seed/launch-timbre/harmonic-rhythm
  cache separation, pad switches preserving the fixed render and prefill
  identity, and `style_cache_path_for()` without mutation.
- `test_pipeline.py`: one resolved seed shared by score and sensor, same-seed
  reproduction, `--form-bars`, composition report fields, cache-hit pre-warm
  skip and end-to-end WAV/MIDI/composition writes.
- `test_music_layers.py`: deterministic renders, full-form arranger, composed
  lead scheduling, style instrument swaps and mixer/heartbeat behaviour.

## Real-model validation

Four 8 s `hybrid` runs at the default 70 BPM, simulated sensor and simulated
audio sink, with the real `mrt2_small` model and generated conditioning:

| Seed | Key | Notes | Strong-beat chord tones | Scale conformity | Max leap | Phrase sim (max) | Identical phrases | Composition digest |
|---:|---|---:|---:|---:|---:|---:|---:|---|
| 101 | G minor | 120 | 1.00 | 0.958 | 6 | 0.763 | 0 | `05a883e7dc08` |
| 202 | Bb minor | 115 | 1.00 | 0.965 | 6 | 0.695 | 0 | `a5fa4ed57b95` |
| 303 | C minor | 114 | 1.00 | 0.939 | 6 | 0.719 | 0 | `5d93a9d8df80` |
| 101 (repeat) | G minor | 120 | 1.00 | 0.958 | 6 | 0.763 | 0 | `05a883e7dc08` |

The three progressions open differently (`Gm9–Ebmaj7–Cm9–D7`,
`Bbm9–F#maj7–Abmaj7–F7b9`, `Cm9–Abmaj7–Fm9–G7`) and the first 16 lead pitches
do not share a contour. Seed 101 repeated byte-identically and its second run
loaded the cached prefill (`cache_hit: true`) instead of recomputing it.

| Run | Mean inference | p50 | p95 | Max | Underruns | Dropped | Prefill |
|---|---:|---:|---:|---:|---:|---:|---|
| 101 cold | 26.24 ms | 26.10 | 29.15 | 44.20 | 0 | 0 | computed, 26.0 s |
| 202 cold | 26.27 ms | 25.79 | 29.33 | 40.66 | 0 | 0 | computed, 25.8 s |
| 303 cold | 32.57 ms | 30.00 | 45.18 | 91.50 | 0 | 0 | computed, 36.1 s |
| 101 repeat | 26.22 ms | 24.90 | 28.65 | 213.57 | 0 | 0 | cache hit |

The inference budget is 40 ms per frame. The repeat's single 213.6 ms maximum
is a one-frame outlier; p95 stayed at 28.65 ms and the buffer recorded no
underrun or dropped frame. All runs peaked at 0.940, had RMS around 0.24 and
reported 0 clipped samples.

A later 4 s seed-101 repeat, run after the cache-aware pre-warm change, printed
no MusicCoCa load and no `Caching style pad` work at all: all eight pad caches
and the prefill state were already present. It loaded the prefill in 0.011 s and
measured 25.99 ms mean / 31.23 ms p95, with 0 underruns and 0 dropped frames.

The final identity check (conditioning caches keyed by launch timbre and
harmonic rhythm) rebuilt seed 101 once, then repeated it: the cold run measured
25.78 ms mean / 29.69 ms p95 and the repeat 24.79 ms mean / 28.32 ms p95, with
`cache_hit: true`, a 0.01 s prefill load, identical `composition.json` digest
(`05a883e7dc08`) and 0 underruns/dropped frames in both.

## Reproduce

```bash
uv run pytest -q

uv run diastole rec --duration 8 --seed 101 --out outputs/check
uv run diastole rec --duration 8 --seed 101 --out outputs/check_repeat
uv run diastole rec --duration 8 --seed 202 --out outputs/check_202
uv run diastole rec --duration 8 --seed 303 --out outputs/check_303
```

Compare `outputs/check/*/composition.json` for the same-seed and cross-seed
checks, and inspect `report.json` for latency, buffer, audio and melody metrics.

Known limits are listed in [`LIMITATIONS.md`](LIMITATIONS.md), including the
rule-based (not learned) composer, 4/4 monophonic lead, form repetition and the
absence of listening tests.
