"""Deterministic instrumental rendering of the session composition.

The module keeps its historical name because the offline renderer and the live
arranger share one voice bank, but the input is now the session's procedural
:class:`~diastole.music.material.LoopMaterial`, not the reference transcription.

The same deterministic pattern function drives both this render and the live
arranger, so the model hears the same groove the listener does.  The render is
also the audio that MusicCoCa and SpectroStream condition on, so replacing the
melody never breaks the MRT2 path.  No FluidSynth or SoundFont is required and
everything is deterministic for a given material and configuration.
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

from diastole import config as cfg
from diastole.config import ArrangementConfig
from diastole.music.material import HarmonyChord, LoopMaterial, pc_name
from diastole.music.styles import StylePreset


# ---------------------------------------------------------------------------
# Small synthesis primitives
# ---------------------------------------------------------------------------


def _adsr(
    n: int,
    sr: int,
    attack: float,
    decay: float,
    sustain: float,
    release: float,
) -> np.ndarray:
    n = max(1, int(n))
    a = min(n, int(max(1, attack * sr)))
    d = min(n - a, int(max(0, decay * sr)))
    r = min(n - a - d, int(max(1, release * sr)))
    s = max(0, n - a - d - r)
    env = np.empty(n, dtype=np.float32)
    pos = 0
    if a:
        env[pos : pos + a] = np.linspace(0.0, 1.0, a, endpoint=False, dtype=np.float32)
        pos += a
    if d:
        env[pos : pos + d] = np.linspace(
            1.0, sustain, d, endpoint=False, dtype=np.float32
        )
        pos += d
    if s:
        env[pos : pos + s] = sustain
        pos += s
    if r:
        env[pos : pos + r] = np.linspace(
            sustain, 0.0, r, endpoint=False, dtype=np.float32
        )
        pos += r
    if pos < n:
        env[pos:] = 0.0
    return env


def _phase(freq: float, n: int, sr: int) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / sr
    return (2.0 * math.pi * freq * t).astype(np.float32)


def _freq(pitch: int) -> float:
    return 440.0 * 2.0 ** ((int(pitch) - 69) / 12.0)


def _bass_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    env = _adsr(n, sr, attack=0.008, decay=0.18, sustain=0.62, release=0.14)
    ph = _phase(_freq(pitch), n, sr)
    tone = (
        np.sin(ph)
        + 0.28 * np.sin(2.0 * ph)
        + 0.10 * np.sin(3.0 * ph)
        + 0.05 * np.sin(4.0 * ph)
    ).astype(np.float32)
    return (0.5 * velocity * tone * env).astype(np.float32)


def _pad_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    env = _adsr(n, sr, attack=0.35, decay=0.45, sustain=0.70, release=0.55)
    ph = _phase(_freq(pitch), n, sr)
    # Two slightly detuned partials make a soft, wide string-like tone.
    detune = 2.0 * math.pi * 0.8 * np.arange(n, dtype=np.float64) / sr
    tone = (
        np.sin(ph + detune.astype(np.float32))
        + np.sin(ph - detune.astype(np.float32))
        + 0.22 * np.sin(2.0 * ph)
        + 0.08 * np.sin(3.0 * ph)
    ).astype(np.float32)
    return (0.16 * velocity * tone * env).astype(np.float32)


def _lead_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    env = _adsr(n, sr, attack=0.012, decay=0.20, sustain=0.45, release=0.22)
    # Slight exponential decay on top of the sustain makes a plucked feel.
    x = np.linspace(0.0, 1.0, n, dtype=np.float32)
    env = env * (0.65 + 0.35 * np.exp(-3.0 * x)).astype(np.float32)
    ph = _phase(_freq(pitch), n, sr)
    tone = (
        np.sin(ph)
        + 0.24 * np.sin(2.0 * ph)
        + 0.10 * np.sin(3.0 * ph)
        + 0.04 * np.sin(4.0 * ph)
    ).astype(np.float32)
    return (0.30 * velocity * tone * env).astype(np.float32)


def _electronic_bass_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Deep, round synth bass with a little saturated harmonic motion."""

    env = _adsr(n, sr, attack=0.003, decay=0.10, sustain=0.70, release=0.04)
    ph = _phase(_freq(pitch), n, sr)
    tone = (
        np.sin(ph)
        + 0.30 * np.sin(2.0 * ph)
        + 0.12 * np.sin(3.0 * ph)
        + 0.05 * np.sin(5.0 * ph)
    ).astype(np.float32)
    # Soft saturation thickens the low mid without making the sub fuzzy.
    tone = np.tanh(1.35 * tone).astype(np.float32)
    click = _noise_burst(n, sr, seed=61 + int(pitch), decay=0.007, highpass=0.35)
    return (velocity * (0.50 * tone * env + 0.035 * click)).astype(np.float32)


def _soften(x: np.ndarray, sr: int, cutoff_hz: float) -> np.ndarray:
    """One-pole low-pass used to darken short synth voices.

    The stabs and arpeggio are the brightest elements of the electronic mix and
    would otherwise carry a "playful" character.  Filtering the voice itself
    (rather than the whole bus) keeps the percussion crisp while making the
    harmony sit further back and darker.
    """

    if x.size == 0:
        return x
    cutoff = min(0.45 * sr, max(20.0, float(cutoff_hz)))
    alpha = math.exp(-2.0 * math.pi * cutoff / int(sr))
    out = np.empty_like(x, dtype=np.float32)
    state = 0.0
    for i, value in enumerate(x):
        state = (1.0 - alpha) * float(value) + alpha * state
        out[i] = state
    return out


def _stab_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Short, dark chord stab (detuned, filtered, slow attack)."""

    env = _adsr(n, sr, attack=0.012, decay=0.24, sustain=0.10, release=0.10)
    ph = _phase(_freq(pitch), n, sr)
    detune = 2.0 * math.pi * 2.2 * np.arange(n, dtype=np.float64) / sr
    tone = (
        np.sin(ph + detune.astype(np.float32))
        + 0.40 * np.sin(2.0 * ph)
        + 0.16 * np.sin(3.0 * ph)
        + 0.06 * np.sin(5.0 * ph)
    ).astype(np.float32)
    click = _noise_burst(n, sr, seed=71 + int(pitch), decay=0.004, highpass=0.25)
    tone = _soften(0.19 * tone * env, sr, 2600.0)
    return (velocity * (tone + 0.012 * click)).astype(np.float32)


def _sub_pad_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Slow, dark pad used as atmosphere rather than harmony-forward texture."""

    env = _adsr(n, sr, attack=1.1, decay=0.8, sustain=0.62, release=0.9)
    ph = _phase(_freq(pitch), n, sr)
    detune = 2.0 * math.pi * 0.45 * np.arange(n, dtype=np.float64) / sr
    tone = (
        np.sin(ph + detune.astype(np.float32))
        + np.sin(ph - detune.astype(np.float32))
        + 0.10 * np.sin(2.0 * ph)
    ).astype(np.float32)
    return (0.12 * velocity * tone * env).astype(np.float32)


def _punch_bass_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Short, harmonic bass layer that gives punch on small speakers.

    The fundamental sits around 150 Hz (one octave above ``ebass``), so it adds
    attack and definition without competing with the heartbeat's 30–70 Hz body.
    """

    env = _adsr(n, sr, attack=0.002, decay=0.075, sustain=0.28, release=0.035)
    ph = _phase(_freq(pitch), n, sr)
    tone = (
        np.sin(ph)
        + 0.48 * np.sin(2.0 * ph)
        + 0.24 * np.sin(3.0 * ph)
        + 0.10 * np.sin(4.0 * ph)
    ).astype(np.float32)
    click = _noise_burst(n, sr, seed=51 + int(pitch), decay=0.006, highpass=0.45)
    return (velocity * (0.34 * tone * env + 0.05 * click)).astype(np.float32)


def _arp_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Muted, filtered pluck; motion and colour rather than a bright hook."""

    env = _adsr(n, sr, attack=0.008, decay=0.18, sustain=0.10, release=0.09)
    ph = _phase(_freq(pitch), n, sr)
    detune = 2.0 * math.pi * 1.6 * np.arange(n, dtype=np.float64) / sr
    tone = (
        np.sin(ph + detune.astype(np.float32))
        + 0.22 * np.sin(2.0 * ph)
        + 0.08 * np.sin(3.0 * ph)
    ).astype(np.float32)
    tone = _soften(0.20 * tone * env, sr, 1900.0)
    return (velocity * tone).astype(np.float32)


def _shimmer_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """High, slow synth layer that adds air without becoming a melody."""

    env = _adsr(n, sr, attack=0.75, decay=0.45, sustain=0.55, release=0.7)
    ph = _phase(_freq(pitch), n, sr)
    detune = 2.0 * math.pi * 0.9 * np.arange(n, dtype=np.float64) / sr
    tone = (
        np.sin(ph + detune.astype(np.float32))
        + np.sin(ph - detune.astype(np.float32))
        + 0.16 * np.sin(2.0 * ph)
        + 0.06 * np.sin(3.0 * ph)
    ).astype(np.float32)
    return (0.06 * velocity * tone * env).astype(np.float32)


def _noise_burst(
    n: int, sr: int, seed: int, decay: float, highpass: float = 0.6
) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    noise = rng.standard_normal(n).astype(np.float32)
    # First difference is a cheap high-pass: hats become bright, not rumbly.
    noise = np.concatenate([noise[:1], np.diff(noise)]).astype(np.float32)
    noise *= highpass
    t = np.arange(n, dtype=np.float64) / sr
    return (noise * np.exp(-t / decay)).astype(np.float32)


def _kick_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    decay = 0.18
    t = np.arange(n, dtype=np.float64) / sr
    freq = 48.0 + 88.0 * np.exp(-t / 0.035)
    phase = 2.0 * math.pi * np.cumsum(freq) / sr
    env = np.exp(-t / decay) * (1.0 - np.exp(-t / 0.003))
    click = _noise_burst(n, sr, seed=11, decay=0.006, highpass=0.35) * 0.12
    return (velocity * (0.95 * np.sin(phase) * env + click)).astype(np.float32)


def _hat_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    decay = 0.12 if int(pitch) >= 46 else 0.035
    noise = _noise_burst(n, sr, seed=23 + int(pitch), decay=decay)
    t = np.arange(n, dtype=np.float64) / sr
    # A few inharmonic high partials make the hat metallic rather than a hiss.
    tone = np.zeros(n, dtype=np.float32)
    for i, freq in enumerate((6200.0, 7900.0, 9800.0, 12400.0)):
        if freq >= 0.45 * sr:
            continue
        tone += (
            0.20
            * np.sin(2.0 * math.pi * freq * t + i * 1.7)
            * np.exp(-t / decay)
        ).astype(np.float32)
    return (velocity * (0.85 * noise + tone)).astype(np.float32)


def _open_hat_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Longer, brighter hat for offbeat lifts."""

    decay = 0.26
    noise = _noise_burst(n, sr, seed=31 + int(pitch), decay=decay, highpass=0.8)
    t = np.arange(n, dtype=np.float64) / sr
    tone = np.zeros(n, dtype=np.float32)
    for i, freq in enumerate((5800.0, 7600.0, 10300.0)):
        if freq >= 0.45 * sr:
            continue
        tone += (
            0.16
            * np.sin(2.0 * math.pi * freq * t + i * 2.3)
            * np.exp(-t / decay)
        ).astype(np.float32)
    return (velocity * (0.80 * noise + tone)).astype(np.float32)


def _shaker_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    noise = _noise_burst(n, sr, seed=41 + int(pitch), decay=0.035, highpass=0.9)
    return (0.50 * velocity * noise).astype(np.float32)


def _snare_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    """Layered electronic snare: noise crack, short tonal body and ghost tail."""

    rng = np.random.default_rng(17 + int(pitch))
    t = np.arange(n, dtype=np.float64) / sr
    noise = rng.standard_normal(n).astype(np.float32)
    noise = np.concatenate([noise[:1], np.diff(noise)]).astype(np.float32)

    # Body pitch drops quickly, like a tight synthetic snare drum.
    body_freq = 165.0 + 95.0 * np.exp(-t / 0.025)
    body_phase = 2.0 * math.pi * np.cumsum(body_freq) / sr
    body_env = np.exp(-t / 0.095) * (1.0 - np.exp(-t / 0.0015))

    # Three closely spaced noise bursts give the layered, produced snare sound.
    burst = np.zeros(n, dtype=np.float32)
    for delay, level in ((0.0, 1.0), (0.007, 0.65), (0.015, 0.40)):
        start = int(delay * sr)
        if start >= n:
            continue
        burst[start:] += (
            level * np.exp(-(t[start:] - delay) / 0.060)
        ).astype(np.float32)

    return (
        velocity
        * (
            0.52 * noise * burst
            + 0.34 * np.sin(body_phase).astype(np.float32) * body_env
            + 0.12 * noise * np.exp(-t / 0.010)
        )
    ).astype(np.float32)


def _clap_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    base = _noise_burst(n, sr, seed=37, decay=0.11, highpass=0.85)
    t = np.arange(n, dtype=np.float64) / sr
    env = np.zeros(n, dtype=np.float32)
    for delay in (0.0, 0.011, 0.023, 0.036):
        start = int(delay * sr)
        if start >= n:
            continue
        env[start:] += np.exp(-(t[start:] - delay) / 0.050).astype(np.float32)
    body = (
        0.16
        * np.sin(2.0 * math.pi * 185.0 * t)
        * np.exp(-t / 0.028)
    ).astype(np.float32)
    return (0.58 * velocity * (base * env + body)).astype(np.float32)


def _tom_voice(pitch: int, n: int, sr: int, velocity: float) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / sr
    freq = _freq(pitch) * (1.0 + 0.55 * np.exp(-t / 0.030))
    phase = 2.0 * math.pi * np.cumsum(freq) / sr
    env = np.exp(-t / 0.17) * (1.0 - np.exp(-t / 0.002))
    noise = _noise_burst(n, sr, seed=81 + int(pitch), decay=0.025, highpass=0.5)
    return (velocity * (0.78 * np.sin(phase) * env + 0.09 * noise)).astype(np.float32)


# Peak ceiling for one hit at full velocity.  The raw drum voices are built by
# layering several noise/tone components and can reach peaks of 2-5, which is
# six to ten times hotter than the bass and forces the mix limiter to pump on
# every backbeat.  Scaling each kind to a fixed ceiling keeps the groove loud
# and present without letting a clap dominate the whole mix.  The scaling is
# linear in velocity, so accents and ghost notes keep their dynamics.
_PERCUSSION_CEILING = {
    "kick": 0.90,
    "snare": 0.92,
    "clap": 0.84,
    "hat": 0.55,
    "openhat": 0.60,
    "shaker": 0.34,
    "tom": 0.85,
}


def _fit_voice_peak(kind: str, wave: np.ndarray, velocity: float) -> np.ndarray:
    """Scale a percussion voice down to its ceiling, never boosting it."""

    ceiling = _PERCUSSION_CEILING.get(kind)
    if ceiling is None or velocity <= 0.0:
        return wave
    peak = float(np.max(np.abs(wave)))
    target = ceiling * velocity
    if peak > target > 0.0:
        return (wave * (target / peak)).astype(np.float32)
    return wave


_VOICE_BUILDERS = {
    "bass": _bass_voice,
    "pad": _pad_voice,
    "lead": _lead_voice,
    "ebass": _electronic_bass_voice,
    "punchbass": _punch_bass_voice,
    "stab": _stab_voice,
    "sub": _sub_pad_voice,
    "arp": _arp_voice,
    "shimmer": _shimmer_voice,
    "kick": _kick_voice,
    "snare": _snare_voice,
    "hat": _hat_voice,
    "openhat": _open_hat_voice,
    "shaker": _shaker_voice,
    "tom": _tom_voice,
    "clap": _clap_voice,
}
_NOMINAL_PEAKS: dict[tuple[str, int], float] = {}


def _nominal_peak(kind: str, sample_rate: int) -> float:
    """Reference peak of a voice kind, used to level style instrument swaps."""

    key = (kind, int(sample_rate))
    if key not in _NOMINAL_PEAKS:
        n = max(1, int(round(0.25 * int(sample_rate))))
        builder = _VOICE_BUILDERS.get(kind, _lead_voice)
        wave = builder(60, n, int(sample_rate), 1.0)
        _NOMINAL_PEAKS[key] = (
            float(np.max(np.abs(wave))) if wave.size else 1.0
        )
    return _NOMINAL_PEAKS[key]


def _add(buffer: np.ndarray, signal: np.ndarray, start: int) -> None:
    if signal.size == 0:
        return
    start = max(0, int(start))
    end = min(buffer.shape[0], start + signal.shape[0])
    if end <= start:
        return
    buffer[start:end] += signal[: end - start]


def _chord_voicing(chord: HarmonyChord, center: int = 60) -> list[int]:
    """Spread the chord tones around ``center`` without muddiness.

    Triads from the analysis keep the original compact voicing.  The composed
    dark-minor chords carry four or five pitch classes; those are stacked
    upwards from a root placed nearest ``center`` so the ninth/seventh colour is
    actually heard instead of being dropped by a three-note window.
    """

    classes = tuple(chord.pitch_classes)
    if len(classes) > 3:
        voices: list[int] = [_pitch_near(chord.root, center)]
        for pc in classes[1:]:
            nxt = voices[-1] + 1
            while nxt % 12 != int(pc) % 12:
                nxt += 1
            voices.append(nxt)
        return sorted(set(p for p in voices if 0 <= p <= 127))

    root = chord.root
    voices = []
    for interval, pc in zip((0, 3, 6), classes):
        target = _pitch_near(pc, center + interval)
        voices.append(target)
    # Double the root one octave up for a fuller pad, but keep it in range.
    if max(voices) < 69:
        voices.append(min(84, voices[0] + 12))
    return sorted(set(voices))[:4]


def _pitch_near(pc: int, center: int) -> int:
    lo = max(0, int(center) - 6)
    hi = min(127, int(center) + 6)
    candidates = [p for p in range(lo, hi + 1) if p % 12 == int(pc) % 12]
    if not candidates:
        return int(center)
    return int(min(candidates, key=lambda p: abs(p - center)))


# Public helpers reused by the live arranger.
def chord_voicing(chord: HarmonyChord, center: int = 60) -> list[int]:
    return _chord_voicing(chord, center)


def pitch_near(pc: int, center: int) -> int:
    return _pitch_near(pc, center)


# ---------------------------------------------------------------------------
# Groove construction
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class GrooveOnset:
    """One beat-relative onset in the deterministic pattern."""

    beat: float
    kind: str
    pitch: int
    duration_beats: float
    velocity: int


def _energy_stage(phrase_bar: int) -> int:
    """0..3 layering stage inside an eight-bar phrase."""

    return min(3, max(0, int(phrase_bar) // 2))


def _bar_groove(
    bar: int,
    chord: HarmonyChord,
    config: ArrangementConfig,
    *,
    phrase_bar: int,
    variation: int,
    include_kick: bool,
) -> list[GrooveOnset]:
    """Build one bar of the electronic pattern.

    The core backbeat is present from the first bar.  Extra 16ths, ghost
    snares, open hats, arpeggios, toms and a phrase-end fill are layered in as
    the eight-bar phrase develops, so the form does not restart at the same
    density every time.
    """

    bar_beat = float(bar * 4)
    half = bool(config.half_time)
    stage = _energy_stage(phrase_bar)
    onsets: list[GrooveOnset] = []

    # -- harmony / atmosphere -------------------------------------------
    if config.enable_pad:
        for pitch in _chord_voicing(chord, center=55):
            onsets.append(GrooveOnset(bar_beat, "sub", pitch, 4.0, 40))
        if stage >= 1:
            for pitch in _chord_voicing(chord, center=72)[:3]:
                onsets.append(GrooveOnset(bar_beat, "shimmer", pitch, 4.0, 22))

    # -- bass -----------------------------------------------------------
    if config.enable_bass:
        root = (
            int(chord.bass_pitch)
            if chord.bass_pitch is not None
            else _pitch_near(chord.root, 38)
        )
        fifth = _pitch_near((chord.root + 7) % 12, root + 7)
        seventh = _pitch_near((chord.root + 10) % 12, root + 10)
        octave = _pitch_near(chord.root, root + 12)
        if half:
            hits = (
                (0.0, root, 1.15, 108),
                (1.5, root, 0.65, 82),
                (2.5, fifth, 0.90, 98),
                (3.5, seventh, 0.50, 80),
            )
            punch = (0.0, 2.5)
            if stage >= 2:
                hits += ((1.75, root, 0.35, 66),)
        else:
            hits = (
                (0.0, root, 0.90, 110),
                (1.5, fifth, 0.55, 92),
                (2.5, root, 0.70, 102),
                (3.0, seventh, 0.45, 82),
                (3.75, octave, 0.35, 76),
            )
            punch = (0.0, 2.5)
            if stage >= 2:
                hits += (
                    (1.75, root, 0.30, 68),
                    (3.25, fifth, 0.30, 72),
                )
        for offset, pitch, duration_beats, velocity in hits:
            onsets.append(
                GrooveOnset(bar_beat + offset, "ebass", pitch, duration_beats, velocity)
            )
            if offset in punch:
                onsets.append(
                    GrooveOnset(
                        bar_beat + offset,
                        "punchbass",
                        pitch + 12,
                        min(0.28, duration_beats),
                        max(54, velocity - 20),
                    )
                )

    # -- chord stabs and arpeggio ---------------------------------------
    if config.enable_pad:
        if half:
            steps = (1.5, 3.5) if stage < 2 else (1.0, 2.5, 3.5)
        elif stage == 0:
            steps = (1.5, 3.5)
        elif stage == 1:
            steps = (1.0, 2.5, 3.5)
        else:
            steps = (0.75, 1.5, 2.75, 3.5)
        for step in steps:
            for pitch in _chord_voicing(chord, center=55):
                onsets.append(
                    GrooveOnset(
                        bar_beat + step,
                        "stab",
                        pitch,
                        0.42 if half else 0.34,
                        56 if step in (1.5, 3.5) else 48,
                    )
                )

        if stage >= 1:
            voicing = _chord_voicing(chord, center=60)
            tones = voicing
            pattern = (0, 1, 2, 1, 3, 2, 1, 0)
            steps = 8 if half else 16
            step_beats = 0.5 if half else 0.25
            for step in range(steps):
                if step % 4 == 0:
                    continue
                pitch = tones[pattern[step % len(pattern)] % len(tones)]
                velocity = 22 + 3 * (step % 3)
                if stage >= 3 and step % 2 == 0:
                    velocity += 4
                onsets.append(
                    GrooveOnset(
                        bar_beat + step * step_beats,
                        "arp",
                        pitch,
                        0.24,
                        min(40, velocity),
                    )
                )

    # -- percussion ------------------------------------------------------
    if config.percussion:
        backbeats = (2.0,) if half else (1.0, 3.0)
        for beat in backbeats:
            velocity = 114 if beat == 3.0 else 106
            onsets.append(
                GrooveOnset(bar_beat + beat, "snare", 38, 0.22, velocity)
            )
            onsets.append(
                GrooveOnset(bar_beat + beat, "clap", 39, 0.18, velocity - 10)
            )
            # A second, slightly later clap widens the backbeat without
            # changing the downbeat timing.
            onsets.append(
                GrooveOnset(bar_beat + beat + 0.012, "clap", 39, 0.13, 72)
            )

        if half:
            for step in (0.5, 1.5, 2.5, 3.5):
                onsets.append(
                    GrooveOnset(bar_beat + step, "hat", 42, 0.08, 58)
                )
            if stage >= 1:
                for step in range(8):
                    onsets.append(
                        GrooveOnset(
                            bar_beat + step * 0.5,
                            "shaker",
                            70,
                            0.05,
                            30 + 4 * (step % 2),
                        )
                    )
            if stage >= 2:
                onsets.append(
                    GrooveOnset(bar_beat + 2.5, "openhat", 46, 0.30, 54)
                )
        else:
            for step in (0.5, 1.5, 2.5, 3.5):
                onsets.append(
                    GrooveOnset(
                        bar_beat + step,
                        "hat",
                        42,
                        0.07,
                        68 if step in (1.5, 3.5) else 56,
                    )
                )
            if stage >= 1:
                for step in range(16):
                    offset = step * 0.25
                    onsets.append(
                        GrooveOnset(
                            bar_beat + offset, "shaker", 70, 0.05, 32 + 4 * (step % 2)
                        )
                    )
                    if step % 2 == 1:
                        onsets.append(
                            GrooveOnset(
                                bar_beat + offset, "hat", 42, 0.03, 24
                            )
                        )
            if stage >= 2:
                onsets.append(
                    GrooveOnset(bar_beat + 1.5, "openhat", 46, 0.20, 50)
                )
                onsets.append(
                    GrooveOnset(bar_beat + 3.5, "openhat", 46, 0.24, 58)
                )

        if stage >= 1:
            ghosts = (0.75, 2.25) if variation == 0 else (1.75, 3.25)
            for step in ghosts:
                onsets.append(
                    GrooveOnset(bar_beat + step, "snare", 38, 0.10, 42)
                )

        if stage >= 2:
            toms = (
                ((1.75, 45), (2.5, 43))
                if variation == 0
                else ((2.75, 45), (3.25, 41))
            )
            for step, pitch in toms:
                onsets.append(
                    GrooveOnset(bar_beat + step, "tom", pitch, 0.16, 64)
                )

        # Phrase-end fill: toms descending and a rising snare roll.  It leads
        # into the next eight-bar phrase instead of stopping abruptly.
        if stage >= 3 and phrase_bar == 7:
            for i, pitch in enumerate((45, 43, 41, 38)):
                onsets.append(
                    GrooveOnset(
                        bar_beat + 3.0 + i * 0.20, "tom", pitch, 0.12, 70 + i * 6
                    )
                )
            for i in range(4):
                onsets.append(
                    GrooveOnset(
                        bar_beat + 3.25 + i * 0.18,
                        "snare",
                        38,
                        0.08,
                        50 + i * 8,
                    )
                )

        # The conditioning render keeps a kick so the model hears a complete
        # electronic drum pattern.  The live accompaniment does not: the
        # heartbeat is the only low pulse in the output.
        if include_kick:
            for beat in (0.0, 1.0, 2.0, 3.0):
                onsets.append(
                    GrooveOnset(
                        bar_beat + beat,
                        "kick",
                        36,
                        0.22,
                        112 if beat == 0.0 else 96,
                    )
                )

    return onsets


def _acoustic_bar(
    bar: int,
    chord: HarmonyChord,
    config: ArrangementConfig,
) -> list[GrooveOnset]:
    """One bar of the acoustic texture: bass, pad and no drums."""

    bar_beat = float(bar * 4)
    onsets: list[GrooveOnset] = []
    if config.enable_pad:
        for pitch in _chord_voicing(chord, center=60):
            onsets.append(
                GrooveOnset(bar_beat, "pad", pitch, 4.0, int(40 + 40 * config.pad_density))
            )
    if config.enable_bass:
        root = (
            int(chord.bass_pitch)
            if chord.bass_pitch is not None
            else _pitch_near(chord.root, 38)
        )
        pulse = max(1.0, float(config.harmonic_rhythm_beats))
        steps = max(1, int(round(4.0 / pulse)))
        for step in range(steps):
            pitch = root
            if step % 2 == 1:
                pitch = _pitch_near((chord.root + 7) % 12, root + 7)
            onsets.append(
                GrooveOnset(
                    bar_beat + step * pulse,
                    "bass",
                    pitch,
                    pulse * 0.95,
                    104 if step == 0 else 86,
                )
            )
    return onsets


def _lead_onsets(material: LoopMaterial, bars: int) -> list[GrooveOnset]:
    """The composed lead, repeated only if the render outlasts the form."""

    onsets: list[GrooveOnset] = []
    form_beats = max(1.0, float(material.loop_length_beats))
    limit = float(bars) * 4.0
    for note in material.theme:
        beat = float(note.beat)
        while beat < limit:
            onsets.append(
                GrooveOnset(
                    beat,
                    "lead",
                    int(note.pitch),
                    max(0.05, float(note.duration_beats)),
                    int(note.velocity),
                )
            )
            beat += form_beats
    return onsets


def arrangement_pattern(
    material: LoopMaterial,
    config: ArrangementConfig | None = None,
    *,
    bars: int,
    include_kick: bool = False,
) -> list[GrooveOnset]:
    """Return the shared pattern for the renderer and the live arranger.

    Using one pattern function keeps the conditioning audio and the live
    accompaniment in the same genre and rhythm.  ``include_kick`` is only used
    for the offline render; the live mix deliberately has no kick.
    """

    config = config or ArrangementConfig()
    onsets: list[GrooveOnset] = []
    for bar in range(max(0, int(bars))):
        chord = material.chord_at_beat(float(bar * 4))
        if chord is None:
            continue
        if config.texture == "acoustic":
            onsets.extend(_acoustic_bar(bar, chord, config))
        else:
            onsets.extend(
                _bar_groove(
                    bar,
                    chord,
                    config,
                    phrase_bar=bar % 8,
                    variation=(bar // 8) % 2,
                    include_kick=include_kick,
                )
            )
    if config.enable_melody:
        onsets.extend(_lead_onsets(material, bars))
    onsets.sort(key=lambda onset: (onset.beat, onset.kind, onset.pitch))
    return onsets


def electronic_pattern(
    material: LoopMaterial,
    config: ArrangementConfig | None = None,
    *,
    bars: int,
    include_kick: bool = False,
) -> list[GrooveOnset]:
    """Backward-compatible name for the shared electronic pattern."""

    config = config or ArrangementConfig()
    if config.texture != "electronic":
        config = dataclasses.replace(config, texture="electronic")
    return arrangement_pattern(
        material, config, bars=bars, include_kick=include_kick
    )


# ---------------------------------------------------------------------------
# Arrangement rendering
# ---------------------------------------------------------------------------


def _reverb(x: np.ndarray, sr: int, decay: float, mix: float, seed: int = 0) -> np.ndarray:
    """Cheap stereo reverb using a synthetic decaying-noise impulse response."""

    if mix <= 0:
        return x
    n = max(1, int(decay * sr))
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) / sr
    shape = np.exp(-t * (5.0 / max(0.1, decay)))
    irs = []
    for _ in range(2):
        ir = rng.standard_normal(n) * shape
        energy = float(np.sqrt(np.sum(ir * ir)))
        irs.append((ir / max(1e-9, energy)).astype(np.float32))
    ir = np.stack(irs, axis=1)
    wet = fftconvolve(x, ir, mode="full", axes=0)[: x.shape[0]]
    return ((1.0 - mix) * x + mix * wet).astype(np.float32)


def render_voice(
    kind: str,
    pitch: int,
    duration: float,
    velocity: float,
    sample_rate: int,
    *,
    timbre: object | None = None,
    fit_release: float = 0.0,
) -> np.ndarray:
    """Render one deterministic voice as a mono float32 buffer.

    ``timbre`` is an optional :class:`~diastole.music.styles.StylePreset`.  It
    remaps the scheduled voice kind to another instrument and tints the result;
    the original peak is restored afterwards, so a style changes the instrument
    without changing the mix level.  With no timbre the rendering is unchanged.

    ``fit_release`` is the fraction of the buffer that receives a soft
    raised-cosine end fade.  It is used only at extreme BPM, where a voice can be
    shorter than its ADSR release and would otherwise end on a sustained value.
    At 0 (the default) the rendered samples are bit-for-bit unchanged.
    """

    n = max(1, int(round(max(0.02, float(duration)) * int(sample_rate))))
    velocity = float(min(1.0, max(0.0, velocity)))
    voice = kind
    if timbre is not None:
        voice = timbre.voice_for(kind)  # type: ignore[attr-defined]
    if voice == "bass":
        wave = _bass_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "pad":
        wave = _pad_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "ebass":
        wave = _electronic_bass_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "punchbass":
        wave = _punch_bass_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "stab":
        wave = _stab_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "sub":
        wave = _sub_pad_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "shimmer":
        wave = _shimmer_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "arp":
        wave = _arp_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "kick":
        wave = _kick_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "snare":
        wave = _snare_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "hat":
        wave = _hat_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "openhat":
        wave = _open_hat_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "shaker":
        wave = _shaker_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "tom":
        wave = _tom_voice(int(pitch), n, int(sample_rate), velocity)
    elif voice == "clap":
        wave = _clap_voice(int(pitch), n, int(sample_rate), velocity)
    else:
        wave = _lead_voice(int(pitch), n, int(sample_rate), velocity)

    if timbre is not None:
        if voice != kind:
            # A swapped instrument must not change the perceived loudness of
            # the part it replaces; level it against a nominal reference first.
            source_peak = _nominal_peak(voice, int(sample_rate))
            target_peak = _nominal_peak(kind, int(sample_rate))
            if source_peak > 0.0:
                wave = (wave * (target_peak / source_peak)).astype(np.float32)
        peak = float(np.max(np.abs(wave))) if wave.size else 0.0
        wave = timbre.colour(wave, int(sample_rate))  # type: ignore[attr-defined]
        coloured_peak = float(np.max(np.abs(wave))) if wave.size else 0.0
        if peak > 0.0 and coloured_peak > 0.0:
            wave = (wave * (peak / coloured_peak)).astype(np.float32)

    wave = _fit_voice_peak(voice, wave, velocity)
    amount = min(0.5, max(0.0, float(fit_release)))
    if amount > 0.0 and wave.size > 1:
        count = max(2, min(wave.size, int(round(amount * wave.size))))
        ramp = np.linspace(0.0, math.pi, count, dtype=np.float64)
        fade = (0.5 + 0.5 * np.cos(ramp)).astype(np.float32)
        wave = wave.copy()
        wave[-count:] *= fade
    return wave


def render_arrangement(
    material: LoopMaterial,
    *,
    seconds: float,
    sample_rate: int = cfg.SAMPLE_RATE,
    config: ArrangementConfig | None = None,
    reverb_mix: float = 0.16,
    seed: int = 0,
    timbre: StylePreset | None = None,
) -> np.ndarray:
    """Render the composed form as stereo float32 audio.

    ``config.texture == "acoustic"`` keeps a bass/pad/lead rendering.
    ``"electronic"`` renders the shared electronic pattern (layered
    snare/clap backbeat, hats, shaker, toms, deep and punch bass, stabs, sub
    pad, arpeggio, shimmer) plus the composed lead.  The live arranger omits the
    kick; this render includes it so the conditioning model hears a complete
    electronic drum pattern.
    """

    config = config or ArrangementConfig()
    spb = 60.0 / max(1.0, float(material.bpm))
    bar_seconds = 4.0 * spb
    n = max(1, int(round(float(seconds) * sample_rate)))
    bars = max(1, int(math.ceil(float(seconds) / max(1e-6, bar_seconds))) + 1)
    pattern = arrangement_pattern(
        material, config, bars=bars, include_kick=config.percussion
    )
    if not pattern:
        return np.zeros((n, 2), dtype=np.float32)

    if config.texture == "acoustic":
        stem_gain = {
            "bass": 0.95,
            "pad": 0.85,
            "lead": 0.75,
        }
        decay = 1.8
        reverb_mix = float(reverb_mix)
    else:
        # Separate stems make the balance explicit and easy to revise.
        stem_gain = {
            "ebass": 0.82,
            "punchbass": 0.48,
            "stab": 0.24,
            "sub": 0.30,
            "shimmer": 0.08,
            "arp": 0.10,
            "lead": 0.34,
            "kick": 0.55,
            "snare": 0.88,
            "clap": 0.68,
            "hat": 0.34,
            "openhat": 0.38,
            "shaker": 0.24,
            "tom": 0.62,
        }
        decay = 0.9
        # A shorter conditioning tail stops the model from learning a
        # continuous noisy wash at the end of every event; the live atmosphere
        # comes from MRT2 itself, not from this offline render's reverb.
        reverb_mix = min(float(reverb_mix), 0.07)

    stems = {kind: np.zeros(n, dtype=np.float32) for kind in stem_gain}
    for onset in pattern:
        if onset.kind not in stems:
            continue
        start = int(round(onset.beat * spb * sample_rate))
        if start >= n:
            continue
        duration = max(0.03, onset.duration_beats * spb)
        _add(
            stems[onset.kind],
            render_voice(
                onset.kind,
                onset.pitch,
                duration,
                onset.velocity / 127.0,
                sample_rate,
                timbre=timbre,
            ),
            start,
        )

    mix = np.zeros(n, dtype=np.float32)
    for kind, gain in stem_gain.items():
        mix += stems[kind] * gain
    stereo = np.stack([mix, mix], axis=1)
    stereo = _reverb(stereo, sample_rate, decay=decay, mix=reverb_mix, seed=seed)
    return _finalise(stereo, sample_rate)


def _finalise(stereo: np.ndarray, sample_rate: int) -> np.ndarray:
    n = stereo.shape[0]
    # Gentle fade at both ends to avoid clicks when cached and reused.
    fade = min(n // 2, int(0.08 * sample_rate))
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
        stereo[:fade] *= ramp
        stereo[-fade:] *= ramp[::-1]

    peak = float(np.max(np.abs(stereo))) if stereo.size else 0.0
    if peak > 0:
        stereo = stereo * (0.89 / peak)
    return np.ascontiguousarray(stereo, dtype=np.float32)


def render_cache_path(
    material: LoopMaterial,
    *,
    seconds: float,
    sample_rate: int = cfg.SAMPLE_RATE,
    config: ArrangementConfig | None = None,
    directory: str | Path | None = None,
    timbre: StylePreset | None = None,
) -> Path:
    config = config or ArrangementConfig()
    directory = Path(directory or (cfg.DEFAULT_CACHE_DIR / "composition"))
    digest = hashlib.sha1()
    for part in (
        material.cache_key(),
        round(float(seconds), 3),
        int(sample_rate),
        config.mode,
        config.texture,
        cfg.COMPOSITION_RENDER_VERSION,
        int(config.percussion),
        int(config.enable_bass),
        int(config.enable_pad),
        int(config.enable_melody),
        config.harmonic_rhythm_beats,
        int(config.half_time),
        timbre.key if timbre is not None else "default",
    ):
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x00")
    return directory / f"composition_render_{digest.hexdigest()[:16]}.wav"


def load_or_render(
    material: LoopMaterial,
    *,
    seconds: float = 48.0,
    sample_rate: int = cfg.SAMPLE_RATE,
    config: ArrangementConfig | None = None,
    directory: str | Path | None = None,
    timbre: StylePreset | None = None,
    force: bool = False,
    progress: callable | None = None,
) -> tuple[np.ndarray, Path]:
    """Return (audio, path); render and cache on first use."""

    import soundfile as sf

    path = render_cache_path(
        material,
        seconds=seconds,
        sample_rate=sample_rate,
        config=config,
        directory=directory,
        timbre=timbre,
    )
    if path.exists() and not force:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        if int(sr) == int(sample_rate):
            if data.shape[1] == 1:
                data = np.concatenate([data, data], axis=1)
            if data.shape[1] >= 2:
                return np.ascontiguousarray(data[:, :2], dtype=np.float32), path
    if progress:
        progress("Rendering the generated composition (first run only)...")
    audio = render_arrangement(
        material,
        seconds=seconds,
        sample_rate=sample_rate,
        config=config,
        timbre=timbre,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), audio, int(sample_rate), subtype="PCM_16")
    if progress:
        progress(f"Rendered {audio.shape[0] / sample_rate:.1f}s -> {path.name}")
    return audio, path


def summary(material: LoopMaterial) -> dict:
    """Compact, JSON-safe description of the generated material."""

    return {
        "seed": int(material.seed),
        "style": material.style,
        "key": material.key_name,
        "form_bars": int(material.form_bars),
        "form_beats": round(float(material.loop_length_beats), 3),
        "form_seconds": round(material.loop_seconds, 3),
        "chord_count": len(material.chords),
        "chords": [chord.as_dict() for chord in material.chords[:16]],
        "phrase_count": len(material.sections),
        "theme_notes": len(material.theme),
        "register": [int(material.register_low), int(material.register_high)],
    }
