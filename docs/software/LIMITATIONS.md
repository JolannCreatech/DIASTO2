# Limitations (honest list)

DIASTOLE is a working prototype, not a finished instrument. These are the real
limits of the current implementation.

## Sensing

- The simulated source and a Garmin BLE heart-rate client are implemented. No
  other device adapter exists, and there is no hardware validation of signal
  quality or strap-specific behaviour.
- The simulator is physiologically plausible (OU jitter, RSA, scenarios), not a
  validated model of any person.
- Sensor dropout keeps the last BPM and marks the state invalid; the music keeps
  playing from the previous state rather than reacting to the dropout.

## Musical control

- MRT2 has **no tempo parameter**. BPM changes event scheduling, density,
  velocity and drum probability; perceived tempo follows the onset pattern. The
  model can still ignore or reinterpret that pattern, especially with high
  temperature or low CFG.
- The mapping is a simple monotonic design, not an aesthetic model. It was not
  tuned by listening tests or users.
- Onset rate and drum-active frames respond clearly (3.43 vs 0.63 onsets/s and
  2.23 vs 0.05 drum-active frames/s in the final demo),
  but "high BPM sounds faster/more energetic" is an indirect, model-dependent
  effect, not a guarantee.
- The legacy scheduler (`--mode legacy`) still uses a fixed 16th-note grid and
  an older pitch-class profile. The default `composed`/`hybrid` modes use the
  session score instead; the legacy path is kept as a fallback and comparison,
  not as the main musical engine.
- High energy shortens note durations, so the mean number of *overlapping* notes
  can be lower at high BPM even though onsets are much more frequent. Event rate
  is the meaningful response metric.

## Composed score and musical layers

- The score is **rule-based, not a learned composition model**. The seed drives
  the key, progression template, motifs, rhythms and phrase transformations;
  the rules enforce chord tones on strong beats, capped leaps, phrase breathing
  gaps and the rejection of identical consecutive phrases. It does not model
  voice-leading, counterpoint or a specific artist's style.
- Harmony is bar-level and functional/diatonic. Borrowed chords, modulations,
  reharmonisation and odd metres are not generated. The lead is monophonic and
  the form is 4/4.
- The default 64-bar form lasts about 3.7 minutes at 70 BPM. A longer session
  repeats that form at the live tempo. Motif returns are deliberate, so
  repetition is part of the design rather than an endless through-composed
  generator.
- Style pads change instruments and the MusicCoCa prompt live; the composed
  notes stay fixed for the session. Launch with `--style` or use a different
  `--seed` to change the piece itself.
- The heartbeat is a fixed lub-dub pattern quantised to the live BPM. It is
  stable and exact, but it is not expressive: there is no swing, human timing,
  or physiological beat-to-beat variation beyond the smoothed BPM. Four
  deterministic per-beat timbre/level variants break the machine-gun repetition
  without introducing randomness or timing drift.
- The heartbeat is shaped with a one-pole low-pass (140 Hz), a longer decay,
  low-passed noise and tanh drive. That makes it deeper and more rounded, but it
  is still a synthetic thump, not a recorded body sound. The low-pass also
  removes some attack definition; `--heartbeat-lowpass 0` restores the brighter
  attack for comparison, and `--heartbeat-subdivision 2` restores the older
  offbeat tick.
- Outside the raw 60-90 BPM sweet spot, heartbeat tails overlap and short voices
  can end before their ADSR release. `extreme_bpm_stabilization` (on by default)
  applies a smooth factor that tightens the heartbeat decay to about 66% and
  adds a soft end fade to short voices. The 60-90 range is a strict dead zone,
  so those renders are bit-for-bit unchanged, but this is a mitigation rather
  than a mastering chain: the limiter still catches transients at very high BPM
  and no human listening test has validated the perceived result.
- The electronic arrangement is a small deterministic numpy synth (sine/tanh
  bass, punch-bass layer, short stabs, sub pad, arpeggio, shimmer, and layered
  synthetic drums). It is functional but not a sample library or a produced
  house record. The kick in the conditioning render is intentionally absent from
  the live mix so the heartbeat remains the only low pulse.
- The arrangement evolves through phrase roles, register shifts, layering and
  fills rather than through a new chord on every bar. There is no separate
  breakdown or key change beyond what the composer writes into the form.
- Each percussion voice is peak-calibrated, but the drum timbres are synthetic:
  the snare/clap are noise-based and can read as bright or "plastic" on some
  systems. `--percussion-gain` and `--no-percussion` are the quickest ablations.
- The MRT2 atmosphere is band-limited to 250 Hz–6 kHz and ducked by both the
  heartbeat and percussion transients. This reduces mud and masking, but it also
  removes MRT2's low end and some of its high sparkle; it cannot supply sub-bass
  or air.
- The MRT2 noise-floor expander (threshold −26 dBFS, 4:1) attenuates the
  continuous between-event bed, but it is a dynamic processor: if the generated
  texture hovers around the threshold it can audibly breathe or pump. It also
  cannot remove noise that sits inside an active texture, and because MRT2
  content varies from run to run, a two-session A/B of the gate differs by more
  than the isolated-bus measurement suggests. It is a targeted mitigation, not a
  guarantee of silence.
- MRT2 can still produce vocal-like or unstable artefacts. The conditioning now
  carries the composed pitched arrangement but excludes the heartbeat and the
  deterministic percussion; filtering and a low gain reduce but do not eliminate
  the problem.
- The agent cannot subjectively hear audio. All claims here are numerical or
  structural; final musical acceptance requires a human listener.

## Generated conditioning and historical assets

- No recording or MIDI file is read at runtime. The conditioning source is a
  **deterministic offline render of the session composition**, cached under
  `.cache/reference/`. By default that render is the electronic groove; the
  acoustic texture uses a sparse bass/pad/lead arrangement.
- Influence is still indirect:
  - 12-token MusicCoCa windows are coarse style descriptors.
  - The prefill seeds a 28 s excerpt of the generated render. A longer session
    drifts away from that context; there is no re-prefill or sliding audio
    context.
  - The form repeats, so style windows derived from the render also repeat.
  - The text style prompt is blended at 0.80 by default, so text and audio
    conditioning both matter. Changing text alone cannot turn an acoustic render
    into a convincing house record; the electronic render and the deterministic
    groove do most of that work.
- The historical *If I Only Had a Heart* MP3 and Basic Pitch transcription
  remain in `assets/music/` for offline analysis and comparison only. Their
  accuracy caveats (merged vocals/accompaniment, noisy upper voice, diatonic
  chord vocabulary) apply to that analysis tool, not to the runtime score.
- The generated output is not expected to quote or reproduce the song's melody:
  the runtime never sees it.
- The pitch-class profile for the legacy scheduler is derived from the composed
  scale and register, not from the historical transcription.

## Model / runtime

- Only `mrt2_small` is usable. `mrt2_base` has a state file but no `.mlxfn` in the
  local assets.
- MLX is pinned to **0.31.1**; 0.32.x fails to import the shipped `.mlxfn`.
- The C++ Magenta runtime cannot be built on this machine (no Metal compiler /
  full Xcode). The Python/MLX path is the only verified path.
- Prefill requires a 650-frame forced pass: ~26 s one-time compute, 8.3 MB state
  cache, ~0.01 s cached load. It is not free at first startup.
- The SpectroStream encoder is traced for a fixed 28 s excerpt. Arbitrary-length
  audio prefill is not supported.

## Latency and playback

- Reported `latency_ms` is **inference time per 40 ms frame** (mean ~25 ms), not
  end-to-end acoustic latency.
- Playback adds the ring-buffer fill (~1.33 s in the acceptance run), a 20 ms
  block, and unmeasured CoreAudio/device latency. The practical delay from
  control change to speaker is therefore on the order of **1.3–1.5 s**, not
  25 ms. This is a deliberate stability trade-off, not a low-latency instrument.
- The heartbeat and accompaniment are rendered in the playback thread, so they
  continue through inference stalls; MRT2 itself will simply hold its last
  buffered material. A sustained underrun still affects only the MRT2 layer.
- On stop, the buffered tail is now drained and recorded
  (`drain_on_stop=True`), so the WAV includes the material that was queued for
  playback.
- The output path has a smoothed per-layer mix, an MRT2 band-pass, a master
  gain, an instant-attack/smooth-release limiter and a hard clip guard. The
  electronic 24 s run had peak 0.940, RMS 0.083, 0 clipped samples and 8
  limiter-reduction blocks; the limiter is catching heartbeat/bass transients
  rather than running continuously, but this is a safety net, not an artistic
  mastering chain. It does not guarantee perceived loudness or spectral
  balance.
- Underruns are faded rather than clicked, but a sustained underrun would still
  be audible as dropout. The acceptance run had zero underruns.
- Startup has a ~0.4 s pre-roll/device-start handoff gap in generation metrics;
  it is excluded from steady-state gap statistics. Audio is protected by the
  pre-roll.

## Reporting

- `report.json` stores one record per 40 ms frame for the whole session. A long
  session grows the JSON linearly (~25 records/s; ~90k records/hour). There is no
  downsampling or retention limit yet.
- The MIDI timeline can extend up to the 1 s scheduler lookahead past the audio
  end, so `timeline.duration_seconds` may be slightly longer than
  `session.audio_seconds`. This is scheduled-but-not-heard material, not a gap.
- The report's "high/low BPM" split is at the session median, not fixed clinical
  thresholds.
- End-to-end acoustic latency and subjective audio quality are not measured
  automatically. No human listening test was performed; validation is numerical
  (non-silence, peak/RMS, clipping) plus successful CoreAudio playback. Musical
  quality should be judged by a listener.
