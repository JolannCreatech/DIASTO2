"""Live style presets for the fullscreen performance pad.

Each pad changes two things that are actually audible:

* the MusicCoCa text prompt fed to MRT2 (the same conditioning channel as
  ``run --style``), and
* the instrument palette/tint of the deterministic accompaniment voices
  (bass, pads, stabs, arpeggio and percussion).

The prompt never touches the heartbeat, the BPM mapping or any mixer gain, so a
pad cannot change the boum-boums or the layer balance.  Applying a preset never
stops the session: the generation thread reads the new tokens and instruments on
its next frame.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np


@dataclasses.dataclass(frozen=True)
class MelodicProfile:
    """How a style shapes the *composed* melody.

    These values are deliberately measurable: density is notes per beat,
    syncopation is the probability of displacing an onset off the quarter-note
    grid, phrase_bars controls the phrase length, and repetition is the weight
    of motif returns.  The procedural composer turns them into notes; the live
    arranger also applies a light version of them when a pad is switched.
    """

    key: str
    density: float
    syncopation: float
    phrase_bars: int
    register_low: int
    register_high: int
    max_leap: int
    repetition: float
    tension: float
    swing: float = 0.0
    rest_probability: float = 0.08
    contour: str = "wave"
    mode: str = "minor"
    rhythm_cells: tuple[tuple[float, ...], ...] = (
        (0.0, 0.75, 1.5, 2.5, 3.0),
        (0.0, 0.5, 1.5, 2.25, 3.0),
        (0.0, 0.75, 1.25, 2.5, 3.25),
    )

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


# The built-in prompt is a dark, deep-house style.  It is not a pad in the UI,
# but it needs the same kind of melodic identity as the eight presets.
DEFAULT_MELODIC_PROFILE = MelodicProfile(
    key="deep_house",
    density=0.50,
    syncopation=0.35,
    phrase_bars=8,
    register_low=60,
    register_high=81,
    max_leap=6,
    repetition=0.65,
    tension=0.40,
    swing=0.0,
    rest_probability=0.08,
    contour="arch",
    mode="minor",
    rhythm_cells=(
        (0.0, 0.75, 1.5, 2.5, 3.0),
        (0.0, 0.5, 1.5, 2.25, 3.0),
        (0.0, 0.75, 1.25, 2.5, 3.25),
    ),
)

# Free-form prompts containing these words get a spacious profile without
# adding a new pad or a new engine style.  This keeps the illustrative
# "ambient / cinematic" direction available through `--style`.
SPACIOUS_MELODIC_PROFILE = MelodicProfile(
    key="spacious",
    density=0.28,
    syncopation=0.18,
    phrase_bars=8,
    register_low=60,
    register_high=86,
    max_leap=10,
    repetition=0.35,
    tension=0.50,
    swing=0.0,
    rest_probability=0.20,
    contour="wave",
    mode="minor",
    rhythm_cells=(
        (0.0, 1.5, 2.5, 3.0),
        (0.0, 1.0, 2.0, 3.0),
        (0.0, 1.25, 2.75),
    ),
)


@dataclasses.dataclass(frozen=True)
class StylePreset:
    """One performance pad.

    ``voice_map`` swaps one deterministic voice for another (for example an
    electronic bass for an upright-style bass).  ``drive`` and ``tone_hz`` tint
    the rendered voice without changing its peak level, so the mixer balance is
    untouched.  ``tone_hz=0`` disables the extra low-pass.  ``melody`` shapes
    the session's composed lead material.
    """

    key: str
    label: str
    prompt: str
    voice_map: tuple[tuple[str, str], ...] = ()
    drive: float = 1.0
    tone_hz: float = 0.0
    melody: MelodicProfile | None = None

    def voice_for(self, kind: str) -> str:
        """Return the instrument used for a scheduled voice kind."""

        for source, target in self.voice_map:
            if kind == source:
                return target
        return kind

    def colour(self, wave: np.ndarray, sample_rate: int) -> np.ndarray:
        """Tint a rendered voice while keeping it at the same peak level.

        The caller restores the original peak after this method returns, so a
        style can radically change the timbre without changing the mix.  The
        filter is a simple one-pole low-pass; the drive is a wet/dry blend of
        soft saturation (not a hard clipper).
        """

        x = np.asarray(wave, dtype=np.float32)
        if x.size == 0:
            return x

        if self.tone_hz > 0:
            cutoff = min(0.45 * int(sample_rate), max(20.0, float(self.tone_hz)))
            alpha = math.exp(-2.0 * math.pi * cutoff / int(sample_rate))
            filtered = np.empty_like(x)
            state = 0.0
            for i, value in enumerate(x):
                state = (1.0 - alpha) * float(value) + alpha * state
                filtered[i] = state
            x = filtered

        if self.drive > 1.0:
            amount = float(self.drive)
            saturated = np.tanh(amount * x) / math.tanh(amount)
            mix = min(1.0, (amount - 1.0) / 1.8)
            x = ((1.0 - mix) * x + mix * saturated).astype(np.float32)

        return x


DEFAULT_STYLE_LABEL = "Built-in dark-minor"

STYLE_PRESETS: tuple[StylePreset, ...] = (
    StylePreset(
        key="techno",
        label="Techno",
        prompt=(
            "peak-time techno, four-on-the-floor kick, rolling analog bassline, "
            "hypnotic minor arpeggio, dark warehouse, instrumental, no vocals"
        ),
        drive=1.22,
        tone_hz=7500.0,
        melody=MelodicProfile(
            key="techno",
            density=0.60,
            syncopation=0.55,
            phrase_bars=4,
            register_low=60,
            register_high=79,
            max_leap=5,
            repetition=0.85,
            tension=0.30,
            rest_probability=0.05,
            contour="static",
            mode="minor",
            rhythm_cells=(
                (0.0, 0.5, 1.0, 1.75, 2.5, 3.0, 3.5),
                (0.0, 0.75, 1.5, 2.0, 2.75, 3.5),
                (0.0, 0.25, 0.75, 1.5, 2.25, 3.25),
            ),
        ),
    ),
    StylePreset(
        key="acoustic",
        label="Acoustic",
        prompt=(
            "solo fingerpicked acoustic guitar, upright bass, brushed drums, "
            "intimate folk, warm wooden room, instrumental, no vocals"
        ),
        voice_map=(
            ("ebass", "bass"),
            ("punchbass", "bass"),
            ("sub", "pad"),
            ("stab", "lead"),
            ("arp", "lead"),
            ("shimmer", "pad"),
            ("snare", "tom"),
            ("clap", "shaker"),
            ("hat", "shaker"),
            ("openhat", "shaker"),
        ),
        drive=0.95,
        tone_hz=5200.0,
        melody=MelodicProfile(
            key="acoustic",
            density=0.40,
            syncopation=0.15,
            phrase_bars=8,
            register_low=57,
            register_high=81,
            max_leap=9,
            repetition=0.45,
            tension=0.45,
            swing=0.02,
            rest_probability=0.12,
            contour="arch",
            mode="major",
            rhythm_cells=(
                (0.0, 0.75, 1.5, 2.0, 3.0),
                (0.0, 0.5, 1.25, 2.0, 2.75),
                (0.0, 1.0, 2.0, 3.0),
            ),
        ),
    ),
    StylePreset(
        key="rock",
        label="Rock",
        prompt=(
            "garage rock band, distorted electric guitar riffs, live drum kit, "
            "overdriven bass, anthemic, instrumental, no vocals"
        ),
        voice_map=(
            ("sub", "pad"),
            ("stab", "lead"),
            ("arp", "lead"),
            ("shimmer", "stab"),
            ("clap", "snare"),
        ),
        drive=1.90,
        tone_hz=10500.0,
        melody=MelodicProfile(
            key="rock",
            density=0.55,
            syncopation=0.25,
            phrase_bars=4,
            register_low=57,
            register_high=79,
            max_leap=7,
            repetition=0.70,
            tension=0.35,
            rest_probability=0.08,
            contour="arch",
            mode="minor",
            rhythm_cells=(
                (0.0, 0.5, 1.0, 2.0, 2.5, 3.0),
                (0.0, 0.75, 1.5, 2.25, 3.0),
                (0.0, 0.5, 1.5, 2.0, 3.0),
            ),
        ),
    ),
    StylePreset(
        key="rnb",
        label="RnB",
        prompt=(
            "smooth contemporary R&B, Rhodes electric piano, fretless bass, "
            "laid-back groove, lush extended chords, instrumental, no vocals"
        ),
        voice_map=(
            ("ebass", "bass"),
            ("punchbass", "bass"),
            ("sub", "pad"),
            ("stab", "pad"),
            ("arp", "lead"),
            ("shimmer", "pad"),
        ),
        drive=1.05,
        tone_hz=5000.0,
        melody=MelodicProfile(
            key="rnb",
            density=0.42,
            syncopation=0.45,
            phrase_bars=8,
            register_low=60,
            register_high=84,
            max_leap=7,
            repetition=0.55,
            tension=0.65,
            swing=0.10,
            rest_probability=0.10,
            contour="wave",
            mode="minor",
            rhythm_cells=(
                (0.0, 0.75, 1.5, 2.25, 3.0, 3.5),
                (0.0, 0.5, 1.25, 2.0, 2.75),
                (0.0, 0.75, 1.75, 2.5, 3.25),
            ),
        ),
    ),
    StylePreset(
        key="pop",
        label="Pop",
        prompt=(
            "bright modern pop, catchy synth hook, punchy drums, clean electric "
            "guitar, uplifting major key, instrumental, no vocals"
        ),
        voice_map=(
            ("sub", "pad"),
            ("stab", "lead"),
            ("arp", "shimmer"),
            ("shimmer", "pad"),
            ("clap", "snare"),
        ),
        drive=1.10,
        tone_hz=0.0,
        melody=MelodicProfile(
            key="pop",
            density=0.50,
            syncopation=0.20,
            phrase_bars=8,
            register_low=60,
            register_high=84,
            max_leap=7,
            repetition=0.75,
            tension=0.35,
            rest_probability=0.08,
            contour="arch",
            mode="major",
            rhythm_cells=(
                (0.0, 0.5, 1.0, 1.5, 2.0, 3.0),
                (0.0, 0.75, 1.5, 2.25, 3.0),
                (0.0, 0.5, 1.25, 2.0, 2.75, 3.5),
            ),
        ),
    ),
    StylePreset(
        key="hip_hop",
        label="Hip hop",
        prompt=(
            "boom bap hip hop, dusty vinyl drums, deep 808 bass, jazzy piano "
            "sample, laid-back swing, instrumental, no vocals"
        ),
        voice_map=(
            ("ebass", "bass"),
            ("sub", "sub"),
            ("stab", "pad"),
            ("arp", "shimmer"),
            ("shimmer", "pad"),
        ),
        drive=1.35,
        tone_hz=3200.0,
        melody=MelodicProfile(
            key="hip_hop",
            density=0.38,
            syncopation=0.50,
            phrase_bars=4,
            register_low=55,
            register_high=79,
            max_leap=7,
            repetition=0.75,
            tension=0.45,
            swing=0.16,
            rest_probability=0.12,
            contour="wave",
            mode="minor",
            rhythm_cells=(
                (0.0, 0.75, 1.5, 2.0, 2.75, 3.25),
                (0.0, 0.5, 1.25, 2.0, 2.75),
                (0.0, 0.75, 1.75, 2.5, 3.25),
            ),
        ),
    ),
    StylePreset(
        key="jazz",
        label="Jazz",
        prompt=(
            "intimate jazz quartet, upright bass, brushed ride cymbal, Rhodes "
            "piano, tenor saxophone, smoky room, instrumental, no vocals"
        ),
        voice_map=(
            ("ebass", "bass"),
            ("punchbass", "bass"),
            ("sub", "pad"),
            ("stab", "lead"),
            ("arp", "lead"),
            ("shimmer", "pad"),
            ("snare", "tom"),
            ("clap", "shaker"),
            ("hat", "shaker"),
            ("openhat", "shaker"),
        ),
        drive=0.90,
        tone_hz=4600.0,
        melody=MelodicProfile(
            key="jazz",
            density=0.62,
            syncopation=0.50,
            phrase_bars=8,
            register_low=58,
            register_high=86,
            max_leap=12,
            repetition=0.35,
            tension=0.85,
            swing=0.14,
            rest_probability=0.10,
            contour="wave",
            mode="dorian",
            rhythm_cells=(
                (0.0, 0.66, 1.33, 2.0, 2.66, 3.33),
                (0.0, 0.5, 1.25, 1.75, 2.5, 3.25),
                (0.0, 0.75, 1.5, 2.25, 3.0),
            ),
        ),
    ),
    StylePreset(
        key="metal",
        label="Metal",
        prompt=(
            "heavy metal, distorted electric guitar, double-kick drums, "
            "palm-muted power chords, aggressive, instrumental, no vocals"
        ),
        voice_map=(
            ("ebass", "punchbass"),
            ("sub", "stab"),
            ("stab", "lead"),
            ("arp", "lead"),
            ("shimmer", "stab"),
            ("clap", "snare"),
        ),
        drive=2.80,
        tone_hz=8500.0,
        melody=MelodicProfile(
            key="metal",
            density=0.70,
            syncopation=0.30,
            phrase_bars=4,
            register_low=55,
            register_high=79,
            max_leap=5,
            repetition=0.80,
            tension=0.55,
            rest_probability=0.04,
            contour="descending",
            mode="minor",
            rhythm_cells=(
                (0.0, 0.25, 0.5, 0.75, 1.5, 2.0, 2.25, 2.5, 3.0, 3.5),
                (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5),
                (0.0, 0.25, 1.0, 1.75, 2.5, 3.25),
            ),
        ),
    ),
)

STYLE_BY_KEY: dict[str, StylePreset] = {preset.key: preset for preset in STYLE_PRESETS}


def style_for_prompt(prompt: str | None) -> StylePreset | None:
    """Return the preset matching ``--style rock`` / an exact prompt, if any."""

    if not prompt:
        return None
    needle = prompt.strip().lower()
    for preset in STYLE_PRESETS:
        if needle in (preset.key.lower(), preset.label.lower(), preset.prompt.lower()):
            return preset
    return None


def melodic_profile_for(prompt: str | None) -> MelodicProfile:
    """Resolve the melodic profile for a style prompt.

    Exact pad keys/labels/prompts win.  Free-form text falls back to a spacious
    profile for ambient/cinematic wording, and to the built-in deep-house
    profile otherwise.  No new pad is added to the performance UI.
    """

    preset = style_for_prompt(prompt)
    if preset is not None and preset.melody is not None:
        return preset.melody
    text = (prompt or "").strip().lower()
    if any(word in text for word in ("ambient", "cinematic", "drone", "spacious")):
        return SPACIOUS_MELODIC_PROFILE
    return DEFAULT_MELODIC_PROFILE
