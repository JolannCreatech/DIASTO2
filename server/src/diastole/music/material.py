"""Canonical musical material shared by the composer, arranger and renderer.

A :class:`LoopMaterial` is the single source of truth for one session: a
bar-level harmonic progression, a form-spanning melody, and the key/style
metadata needed to explain how it was generated.  The procedural composer
builds it, the live arranger schedules it against the heart-rate clock, and the
offline renderer turns it into the audio that conditions Magenta RealTime 2.

The module deliberately has no dependency on MIDI, NumPy or the model runtime so
it can also describe historical analysis material without dragging the old
reference-song path into the live pipeline.
"""

from __future__ import annotations

import dataclasses

PITCH_CLASS_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


def pc_name(pitch: int) -> str:
    """Return the canonical name of a pitch class (C, C#, D, Eb, ...)."""

    return PITCH_CLASS_NAMES[int(pitch) % 12]


def pitch_name(pitch: int) -> str:
    """Return a scientific pitch name such as ``C4``."""

    return f"{pc_name(pitch)}{int(pitch) // 12 - 1}"


def nearest_pitch(pitch_class: int, center: int, low: int = 0, high: int = 127) -> int:
    """Place ``pitch_class`` on the nearest MIDI note to ``center`` in range."""

    lo = max(int(low), int(center) - 6)
    hi = min(int(high), int(center) + 6)
    candidates = [p for p in range(lo, hi + 1) if p % 12 == int(pitch_class) % 12]
    if not candidates:
        # Fall back to the closest octave inside the absolute range.
        candidates = [p for p in range(int(low), int(high) + 1) if p % 12 == int(pitch_class) % 12]
    if not candidates:
        return int(min(int(high), max(int(low), int(center))))
    return int(min(candidates, key=lambda p: abs(p - int(center))))


@dataclasses.dataclass(frozen=True)
class HarmonyChord:
    """One bar-level chord in a generated or historical progression.

    ``pitch_classes`` is ordered from the root upwards and may include
    sevenths/ninths.  ``start_beat``/``end_beat`` are absolute beats inside the
    material form; the arranger can therefore look up a chord without knowing
    anything else about the composition.
    """

    symbol: str
    root: int
    bass_pitch: int | None
    pitch_classes: tuple[int, ...]
    start_beat: float = 0.0
    end_beat: float = 0.0

    def __str__(self) -> str:
        return self.symbol

    @property
    def duration_beats(self) -> float:
        return max(0.0, float(self.end_beat) - float(self.start_beat))

    def contains_beat(self, beat: float) -> bool:
        return self.start_beat <= beat < self.end_beat

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "root": pc_name(self.root),
            "bass": pitch_name(self.bass_pitch) if self.bass_pitch is not None else None,
            "pitch_classes": [int(pc) for pc in self.pitch_classes],
            "start_beat": round(float(self.start_beat), 3),
            "end_beat": round(float(self.end_beat), 3),
        }


@dataclasses.dataclass(frozen=True)
class MelodyNote:
    """One composed lead note.

    The extra metadata is not required for sounding the note; it lets tests and
    the session report measure musical constraints (chord-tone placement,
    strong-beat behaviour, phrase identity) without re-analysing the audio.
    """

    beat: float
    duration_beats: float
    pitch: int
    velocity: int = 90
    phrase: int = -1
    motif: int = -1
    role: str = ""
    strong_beat: bool = False
    chord_tone: bool = False
    scale_degree: int = 0

    @property
    def end_beat(self) -> float:
        return float(self.beat) + float(self.duration_beats)

    def as_dict(self) -> dict:
        return {
            "beat": round(float(self.beat), 3),
            "duration_beats": round(float(self.duration_beats), 3),
            "pitch": int(self.pitch),
            "name": pitch_name(self.pitch),
            "velocity": int(self.velocity),
            "phrase": int(self.phrase),
            "motif": int(self.motif),
            "role": self.role,
            "strong_beat": bool(self.strong_beat),
            "chord_tone": bool(self.chord_tone),
        }


@dataclasses.dataclass(frozen=True)
class Phrase:
    """A composed phrase and the transformation that produced it."""

    index: int
    start_beat: float
    bars: int
    label: str
    motif: int
    transform: str
    register_shift: int = 0
    density: float = 1.0
    notes: tuple[MelodyNote, ...] = ()

    @property
    def length_beats(self) -> float:
        return float(self.bars) * 4.0

    def as_dict(self) -> dict:
        return {
            "index": int(self.index),
            "start_beat": round(float(self.start_beat), 3),
            "bars": int(self.bars),
            "label": self.label,
            "motif": int(self.motif),
            "transform": self.transform,
            "register_shift": int(self.register_shift),
            "density": round(float(self.density), 3),
            "notes": len(self.notes),
            "pitches": [int(n.pitch) for n in self.notes],
        }


@dataclasses.dataclass(frozen=True)
class LoopMaterial:
    """The complete material for one session form."""

    bpm: float
    chords: tuple[HarmonyChord, ...]
    theme: tuple[MelodyNote, ...]
    loop_start_beat: float = 0.0
    loop_length_beats: float = 0.0
    sections: tuple[Phrase, ...] = ()
    key_tonic: int = 0
    key_mode: str = "minor"
    scale_pcs: tuple[int, ...] = ()
    register_low: int = 60
    register_high: int = 81
    seed: int = 0
    style: str = "deep_house"
    form_bars: int = 0

    @property
    def loop_seconds(self) -> float:
        return float(self.loop_length_beats) * 60.0 / max(1.0, float(self.bpm))

    @property
    def form_beats(self) -> float:
        return float(self.loop_length_beats)

    @property
    def key_name(self) -> str:
        return f"{pc_name(self.key_tonic)} {self.key_mode}"

    def chord_at_beat(self, beat: float) -> HarmonyChord | None:
        """Return the bar-level chord containing an absolute form beat."""

        if not self.chords:
            return None
        position = float(beat)
        if self.loop_length_beats > 0:
            position = position % float(self.loop_length_beats)
        for chord in self.chords:
            if chord.start_beat <= position < chord.end_beat:
                return chord
        # A beat exactly at the end of the form belongs to the first chord.
        return self.chords[0]

    def cache_key(self) -> str:
        """Stable description used by render/style/prefill caches."""

        chord_part = "|".join(
            f"{c.start_beat:.2f}:{c.symbol}:{','.join(map(str, c.pitch_classes))}"
            for c in self.chords
        )
        note_part = "|".join(
            f"{n.beat:.2f}:{n.duration_beats:.2f}:{n.pitch}:{n.velocity}"
            for n in self.theme
        )
        return (
            f"seed={self.seed};style={self.style};key={self.key_tonic}:{self.key_mode};"
            f"bpm={self.bpm:.2f};form={self.form_bars}:{self.loop_length_beats:.2f};"
            f"chords={chord_part};notes={note_part}"
        )

    def as_dict(self) -> dict:
        return {
            "seed": int(self.seed),
            "style": self.style,
            "key": self.key_name,
            "key_tonic": int(self.key_tonic),
            "key_mode": self.key_mode,
            "scale_pcs": [int(pc) for pc in self.scale_pcs],
            "register_low": int(self.register_low),
            "register_high": int(self.register_high),
            "bpm": round(float(self.bpm), 3),
            "form_bars": int(self.form_bars),
            "form_beats": round(float(self.loop_length_beats), 3),
            "chords": [c.as_dict() for c in self.chords],
            "phrases": [p.as_dict() for p in self.sections],
            "theme_notes": len(self.theme),
        }
