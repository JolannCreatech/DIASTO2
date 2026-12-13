"""Session-seeded procedural composition.

The composer builds an original form from a seed: a key, a functional harmonic
progression, a small motif bank, and phrases that develop those motifs.  It has
no knowledge of the historical reference transcription; the seed, style profile
and form length are the only inputs.

Musical rules are explicit and testable:

* melody notes are chord tones on strong beats and chord/scale tones elsewhere;
* leaps are capped by the style profile and large leaps are followed by a
  stepwise resolution;
* each phrase leaves a breathing gap at its end;
* motif returns are transformed (sequence, inversion, ornament, augmentation,
  fragmentation) rather than copied;
* consecutive phrases are checked for near-identity and varied if necessary.

Everything is deterministic for a given seed.  Different seeds change the key,
progression, motifs and rhythm cells.
"""

from __future__ import annotations

import dataclasses
import difflib
import math
import random
from collections import Counter

from diastole.music.material import (
    HarmonyChord,
    LoopMaterial,
    MelodyNote,
    Phrase,
    nearest_pitch,
    pc_name,
)
from diastole.music.styles import (
    DEFAULT_MELODIC_PROFILE,
    MelodicProfile,
    StylePreset,
    melodic_profile_for,
)

# Semitone layouts used for melody realisation.  Chord construction can borrow
# colours (for example a b9 on a dominant) without changing the melodic scale.
_SCALES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
}

_QUALITY_INTERVALS: dict[str, tuple[int, int, int]] = {
    "maj": (4, 7, 11),
    "min": (3, 7, 10),
    "dom": (4, 7, 10),
    "dim": (3, 6, 9),
    "aug": (4, 8, 11),
}

# Progression templates are eight bars of (semitone offset, quality, extension)
# relative to the session tonic.  They are intentionally short functional
# cycles; the form repeats them with substitutions so the harmony develops
# without losing identity.
_TEMPLATES: dict[str, tuple[tuple[tuple[int, str, int], ...], ...]] = {
    "deep_house": (
        (
            (0, "min", 9),
            (8, "maj", 7),
            (5, "min", 9),
            (7, "dom", 7),
            (0, "min", 9),
            (8, "maj", 7),
            (1, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 9),
            (8, "maj", 7),
            (10, "maj", 7),
            (7, "dom", 9),
            (0, "min", 9),
            (5, "min", 9),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 9),
            (5, "min", 9),
            (8, "maj", 7),
            (7, "dom", 7),
            (0, "min", 9),
            (10, "maj", 7),
            (8, "maj", 7),
            (7, "dom", 9),
        ),
    ),
    "techno": (
        (
            (0, "min", 7),
            (0, "min", 7),
            (8, "maj", 7),
            (10, "maj", 7),
            (0, "min", 7),
            (5, "min", 7),
            (3, "maj", 7),
            (7, "min", 7),
        ),
        (
            (0, "min", 7),
            (0, "min", 7),
            (1, "maj", 7),
            (0, "min", 7),
            (8, "maj", 7),
            (10, "maj", 7),
            (0, "min", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (3, "maj", 7),
            (8, "maj", 7),
            (10, "maj", 7),
            (0, "min", 7),
            (5, "min", 7),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
    ),
    "acoustic": (
        (
            (0, "maj", 9),
            (7, "maj", 7),
            (9, "min", 7),
            (5, "maj", 9),
            (0, "maj", 9),
            (7, "maj", 7),
            (5, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "maj", 9),
            (5, "maj", 7),
            (9, "min", 7),
            (7, "maj", 7),
            (0, "maj", 9),
            (9, "min", 7),
            (5, "maj", 9),
            (7, "dom", 7),
        ),
        (
            (0, "maj", 7),
            (9, "min", 7),
            (5, "maj", 7),
            (7, "maj", 7),
            (0, "maj", 9),
            (5, "maj", 9),
            (9, "min", 7),
            (7, "dom", 9),
        ),
    ),
    "rock": (
        (
            (0, "min", 7),
            (8, "maj", 7),
            (3, "maj", 7),
            (10, "maj", 7),
            (0, "min", 7),
            (5, "min", 7),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (10, "maj", 7),
            (8, "maj", 7),
            (7, "dom", 7),
            (0, "min", 7),
            (3, "maj", 7),
            (5, "min", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (5, "min", 7),
            (8, "maj", 7),
            (3, "maj", 7),
            (0, "min", 7),
            (10, "maj", 7),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
    ),
    "rnb": (
        (
            (0, "min", 9),
            (5, "min", 9),
            (8, "maj", 9),
            (7, "dom", 9),
            (0, "min", 9),
            (3, "maj", 9),
            (5, "min", 9),
            (7, "dom", 9),
        ),
        (
            (0, "min", 9),
            (8, "maj", 9),
            (5, "min", 9),
            (7, "dom", 9),
            (0, "min", 9),
            (10, "maj", 9),
            (8, "maj", 9),
            (7, "dom", 9),
        ),
        (
            (2, "min", 9),
            (7, "dom", 9),
            (0, "min", 9),
            (9, "maj", 9),
            (2, "min", 9),
            (5, "min", 9),
            (8, "maj", 9),
            (7, "dom", 9),
        ),
    ),
    "pop": (
        (
            (0, "maj", 9),
            (7, "maj", 7),
            (9, "min", 7),
            (5, "maj", 9),
            (0, "maj", 9),
            (7, "maj", 7),
            (5, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (9, "min", 7),
            (5, "maj", 7),
            (0, "maj", 9),
            (7, "maj", 7),
            (9, "min", 7),
            (5, "maj", 9),
            (7, "maj", 7),
            (0, "maj", 9),
        ),
        (
            (0, "maj", 9),
            (9, "min", 7),
            (5, "maj", 7),
            (7, "maj", 7),
            (0, "maj", 9),
            (5, "maj", 9),
            (9, "min", 7),
            (7, "dom", 7),
        ),
    ),
    "hip_hop": (
        (
            (0, "min", 7),
            (5, "min", 7),
            (8, "maj", 7),
            (7, "dom", 7),
            (0, "min", 7),
            (3, "maj", 7),
            (5, "min", 7),
            (7, "dom", 9),
        ),
        (
            (0, "min", 9),
            (8, "maj", 7),
            (5, "min", 9),
            (7, "dom", 9),
            (0, "min", 9),
            (10, "maj", 7),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (3, "maj", 7),
            (5, "min", 7),
            (7, "dom", 7),
            (0, "min", 7),
            (8, "maj", 7),
            (5, "min", 9),
            (7, "dom", 7),
        ),
    ),
    "jazz": (
        (
            (2, "min", 9),
            (7, "dom", 9),
            (0, "maj", 9),
            (9, "min", 9),
            (2, "min", 9),
            (7, "dom", 9),
            (0, "maj", 9),
            (5, "dom", 9),
        ),
        (
            (0, "maj", 9),
            (9, "min", 9),
            (2, "min", 9),
            (7, "dom", 9),
            (0, "maj", 9),
            (5, "maj", 9),
            (9, "min", 9),
            (7, "dom", 9),
        ),
        (
            (0, "min", 9),
            (5, "min", 9),
            (8, "maj", 9),
            (7, "dom", 9),
            (0, "min", 9),
            (3, "maj", 9),
            (5, "min", 9),
            (7, "dom", 9),
        ),
    ),
    "metal": (
        (
            (0, "min", 7),
            (8, "maj", 7),
            (3, "maj", 7),
            (10, "maj", 7),
            (0, "min", 7),
            (5, "min", 7),
            (8, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (1, "maj", 7),
            (0, "min", 7),
            (7, "dom", 7),
            (0, "min", 7),
            (8, "maj", 7),
            (10, "maj", 7),
            (7, "dom", 7),
        ),
        (
            (0, "min", 7),
            (3, "maj", 7),
            (5, "min", 7),
            (7, "dom", 7),
            (0, "min", 7),
            (8, "maj", 7),
            (10, "maj", 7),
            (7, "dom", 7),
        ),
    ),
}


@dataclasses.dataclass(frozen=True)
class Composition:
    """An original, reproducible session composition."""

    seed: int
    style_key: str
    style_label: str
    profile: MelodicProfile
    bpm: float
    beats_per_bar: int
    key_tonic: int
    key_mode: str
    scale_pcs: tuple[int, ...]
    chords: tuple[HarmonyChord, ...]
    phrases: tuple[Phrase, ...]
    notes: tuple[MelodyNote, ...]
    form_bars: int
    metrics: dict

    @property
    def key_name(self) -> str:
        return f"{pc_name(self.key_tonic)} {self.key_mode}"

    @property
    def form_beats(self) -> float:
        return float(self.form_bars) * float(self.beats_per_bar)

    @property
    def material(self) -> LoopMaterial:
        return LoopMaterial(
            bpm=self.bpm,
            chords=self.chords,
            theme=self.notes,
            loop_start_beat=0.0,
            loop_length_beats=self.form_beats,
            sections=self.phrases,
            key_tonic=self.key_tonic,
            key_mode=self.key_mode,
            scale_pcs=self.scale_pcs,
            register_low=int(self.profile.register_low),
            register_high=int(self.profile.register_high),
            seed=self.seed,
            style=self.style_key,
            form_bars=self.form_bars,
        )

    def cache_key(self) -> str:
        return self.material.cache_key()

    def as_dict(self) -> dict:
        return {
            "seed": int(self.seed),
            "style": self.style_key,
            "style_label": self.style_label,
            "profile": self.profile.as_dict(),
            "bpm": round(float(self.bpm), 3),
            "key": self.key_name,
            "key_tonic": int(self.key_tonic),
            "key_mode": self.key_mode,
            "scale_pcs": [int(pc) for pc in self.scale_pcs],
            "form_bars": int(self.form_bars),
            "form_beats": round(self.form_beats, 3),
            "phrase_count": len(self.phrases),
            "chords": [chord.as_dict() for chord in self.chords],
            "phrases": [phrase.as_dict() for phrase in self.phrases],
            "notes": [note.as_dict() for note in self.notes],
            "metrics": dict(self.metrics),
        }


@dataclasses.dataclass(frozen=True)
class _Motif:
    index: int
    beats: float
    onsets: tuple[float, ...]
    durations: tuple[float, ...]
    degrees: tuple[int, ...]
    contour: str


# role, transform, register shift, density scale, motif id
_ROLE_SCHEDULE: tuple[tuple[str, str, int, float, int], ...] = (
    ("statement", "none", 0, 1.00, 0),
    ("answer", "sequence", 0, 0.95, 0),
    ("development", "invert", 0, 1.05, 1),
    ("return", "ornament", 0, 0.95, 0),
    ("contrast", "fragment", 2, 0.90, 1),
    ("answer", "augment", 0, 0.90, 0),
    ("climax", "sequence", 5, 1.15, 0),
    ("release", "sparse", -3, 0.65, 2),
)


class _Composer:
    def __init__(
        self,
        seed: int,
        profile: MelodicProfile,
        *,
        bpm: float,
        form_bars: int,
    ) -> None:
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.profile = profile
        self.bpm = float(bpm)
        self.beats_per_bar = 4
        self.phrase_bars = max(1, int(profile.phrase_bars))
        requested = max(self.phrase_bars, int(form_bars))
        self.form_bars = max(
            self.phrase_bars, (requested // self.phrase_bars) * self.phrase_bars
        )
        self.form_beats = float(self.form_bars * self.beats_per_bar)
        self.key_mode = profile.mode if profile.mode in _SCALES else "minor"
        self.scale_intervals = _SCALES[self.key_mode]
        self.key_tonic = self._choose_tonic()
        self.scale_pcs = tuple(
            (self.key_tonic + interval) % 12 for interval in self.scale_intervals
        )
        self.minor_context = self.key_mode in ("minor", "harmonic_minor", "dorian")
        template = self.rng.choice(
            _TEMPLATES.get(profile.key, _TEMPLATES["deep_house"])
        )
        self.template = template
        self.chords = self._build_chords(template)
        self.motifs = tuple(self._make_motif(index) for index in range(3))
        self._last_pitch: int | None = None
        self.phrases, self.notes = self._build_form()

    # -- key / harmony ---------------------------------------------------
    def _choose_tonic(self) -> int:
        if self.key_mode == "major":
            choices = (0, 2, 4, 5, 7, 9, 11)
        else:
            choices = (0, 2, 3, 5, 7, 8, 10)
        return int(self.rng.choice(choices))

    def _build_chords(
        self, template: tuple[tuple[int, str, int], ...]
    ) -> tuple[HarmonyChord, ...]:
        chords: list[HarmonyChord] = []
        for bar in range(self.form_bars):
            section = bar // 8
            bar_in_section = bar % 8
            spec = template[bar_in_section]
            if section > 0:
                spec = self._vary_spec(template, section, bar_in_section)
            inversion = 1 if section % 4 == 2 and bar_in_section in (2, 6) else 0
            start = float(bar * self.beats_per_bar)
            chords.append(
                self._make_chord(
                    spec[0],
                    spec[1],
                    spec[2],
                    start,
                    start + float(self.beats_per_bar),
                    inversion=inversion,
                )
            )
        return tuple(chords)

    def _vary_spec(
        self,
        template: tuple[tuple[int, str, int], ...],
        section: int,
        bar: int,
    ) -> tuple[int, str, int]:
        specs = list(template)
        variation = section % 4
        if variation == 1:
            # Turnaround: the section pulls back to the tonic.
            specs[-1] = (7, "dom", 9)
        elif variation == 2:
            # Relative-colour opening and a subdominant answer.
            if self.minor_context:
                specs[0] = (8, "maj", 9)
                specs[4] = (5, "min", 9)
            else:
                specs[0] = (9, "min", 7)
                specs[4] = (5, "maj", 9)
        elif variation == 3:
            # Lift the middle of the section without changing the key.
            if self.minor_context:
                specs[2] = (3, "maj", 7)
                specs[6] = (10, "maj", 7)
            else:
                specs[2] = (4, "maj", 7)
                specs[6] = (2, "min", 7)
        return specs[bar]

    def _make_chord(
        self,
        offset: int,
        quality: str,
        extension: int,
        start: float,
        end: float,
        *,
        inversion: int = 0,
    ) -> HarmonyChord:
        root = (self.key_tonic + int(offset)) % 12
        third, fifth, seventh = _QUALITY_INTERVALS[quality]
        pcs = [0, third, fifth]
        if extension >= 7:
            pcs.append(seventh)
        if extension >= 9:
            # Dominants in a minor context use a b9 for the harmonic-minor
            # pull; other extensions use the diatonic ninth.
            ninth = 1 if quality == "dom" and self.minor_context else 2
            pcs.append(ninth)
        if extension >= 11:
            pcs.append(5)
        pitch_classes = tuple(dict.fromkeys((root + interval) % 12 for interval in pcs))
        suffix = self._chord_suffix(quality, extension)
        bass_pc = pitch_classes[min(inversion, len(pitch_classes) - 1)]
        bass_pitch = nearest_pitch(bass_pc, 38 if inversion == 0 else 40, 28, 52)
        return HarmonyChord(
            symbol=f"{pc_name(root)}{suffix}",
            root=root,
            bass_pitch=bass_pitch,
            pitch_classes=pitch_classes,
            start_beat=float(start),
            end_beat=float(end),
        )

    @staticmethod
    def _chord_suffix(quality: str, extension: int) -> str:
        if quality == "maj":
            if extension >= 9:
                return "maj9"
            return "maj7" if extension >= 7 else ""
        if quality == "min":
            if extension >= 9:
                return "m9"
            return "m7" if extension >= 7 else "m"
        if quality == "dom":
            if extension >= 9:
                return "7b9" if extension == 9 else "9"
            return "7" if extension >= 7 else ""
        if quality == "dim":
            return "dim7" if extension >= 7 else "dim"
        return "aug"

    # -- motifs ----------------------------------------------------------
    def _make_motif(self, index: int) -> _Motif:
        beats = max(4.0, min(16.0, float(self.phrase_bars) * 4.0 / 2.0))
        onsets = self._rhythm(beats, index)
        degrees = self._degrees(len(onsets), index)
        durations = self._durations(onsets, beats)
        contours = ("arch", "wave", "ascending", "descending", "static")
        contour = contours[(index + self.rng.randrange(len(contours))) % len(contours)]
        return _Motif(
            index=index,
            beats=beats,
            onsets=tuple(onsets),
            durations=tuple(durations),
            degrees=tuple(degrees),
            contour=contour,
        )

    def _rhythm(self, beats: float, motif_index: int) -> list[float]:
        cells = self.profile.rhythm_cells
        onsets: list[float] = []
        bars = max(1, int(math.ceil(beats / 4.0)))
        for bar in range(bars):
            if bar > 0 and self.rng.random() < self.profile.rest_probability:
                continue
            cell = self.rng.choice(cells)
            for offset in cell:
                beat = bar * 4.0 + float(offset)
                if beat >= beats - 0.75:
                    continue
                # Swing pushes the offbeat 8th later without moving downbeats.
                if self.profile.swing > 0.0 and abs((beat % 1.0) - 0.5) < 1e-6:
                    beat += self.profile.swing * 0.25
                onsets.append(round(beat * 4.0) / 4.0)

        # Syncopation displaces a small number of onsets off the quarter grid.
        if onsets and self.rng.random() < self.profile.syncopation:
            index = self.rng.randrange(max(1, len(onsets) // 3), len(onsets))
            shift = self.rng.choice((-0.25, 0.25))
            onsets[index] = round((onsets[index] + shift) * 4.0) / 4.0

        onsets = sorted({value for value in onsets if 0.0 <= value < beats - 0.75})
        if not onsets:
            onsets = [0.0]

        target = max(3, int(round(self.profile.density * beats)))
        if len(onsets) > target:
            keep = {0, len(onsets) - 1}
            while len(keep) < target:
                keep.add(self.rng.randrange(len(onsets)))
            onsets = [onsets[i] for i in sorted(keep)]
        if onsets[0] > 0.5:
            onsets.insert(0, 0.0)
        return onsets

    def _degrees(self, count: int, motif_index: int) -> list[int]:
        if count <= 0:
            return []
        degree = self.rng.choice((0, 1, 2, 3, 4))
        degrees: list[int] = []
        steps = (-2, -1, 0, 1, 2, 3)
        for index in range(count):
            t = index / max(1, count - 1)
            contour = ("arch", "wave", "ascending", "descending", "static")[
                (motif_index + 1) % 5
            ]
            if contour == "arch":
                direction = 1.0 if t < 0.5 else -1.0
            elif contour == "ascending":
                direction = 1.0
            elif contour == "descending":
                direction = -1.0
            elif contour == "static":
                direction = 0.0
            else:
                direction = 1.0 if int(t * 4.0) % 2 == 0 else -1.0
            weights = []
            for step in steps:
                if step == 0:
                    weight = 0.35
                elif step * direction > 0:
                    weight = 1.25
                elif step * direction < 0:
                    weight = 0.70
                else:
                    weight = 0.55
                if abs(step) >= 3:
                    weight *= 0.35
                weights.append(weight)
            if len(degrees) >= 2 and degrees[-1] == degrees[-2]:
                weights[2] = 0.02  # discourage a third identical note
            step = self.rng.choices(steps, weights=weights, k=1)[0]
            degree = max(-3, min(9, degree + step))
            degrees.append(degree)
        return degrees

    def _durations(self, onsets: list[float], beats: float) -> list[float]:
        durations: list[float] = []
        for index, onset in enumerate(onsets):
            if index + 1 < len(onsets):
                gap = onsets[index + 1] - onset
            else:
                gap = min(2.0, beats - onset)
            duration = max(0.25, min(2.0, gap * 0.85))
            durations.append(round(duration * 4.0) / 4.0)
        return durations

    # -- form / phrases --------------------------------------------------
    def _build_form(self) -> tuple[tuple[Phrase, ...], tuple[MelodyNote, ...]]:
        phrases: list[Phrase] = []
        all_notes: list[MelodyNote] = []
        previous_notes: list[MelodyNote] | None = None
        phrase_beats = self.phrase_bars * self.beats_per_bar
        n_phrases = max(1, self.form_bars // self.phrase_bars)

        for index in range(n_phrases):
            role, transform, register_shift, density_scale, motif_id = _ROLE_SCHEDULE[
                index % len(_ROLE_SCHEDULE)
            ]
            if index >= len(_ROLE_SCHEDULE):
                cycle = index // len(_ROLE_SCHEDULE)
                motif_id = (motif_id + cycle) % len(self.motifs)
                if cycle % 2 == 1:
                    register_shift += 1
                    transform = "sequence" if transform == "none" else transform
            start = float(index * phrase_beats)
            notes = self._realise_phrase(
                index=index,
                start=start,
                motif_id=motif_id,
                transform=transform,
                register_shift=register_shift,
                density_scale=density_scale,
                role=role,
            )
            if (
                previous_notes is not None
                and self._similarity(previous_notes, notes) > 0.97
                and role not in ("return", "answer")
            ):
                notes = self._force_variation(notes, start, phrase_beats)
                self._last_pitch = notes[-1].pitch if notes else self._last_pitch
            phrase = Phrase(
                index=index,
                start_beat=start,
                bars=self.phrase_bars,
                label=role,
                motif=motif_id,
                transform=transform,
                register_shift=register_shift,
                density=density_scale,
                notes=tuple(notes),
            )
            phrases.append(phrase)
            all_notes.extend(notes)
            previous_notes = notes

        all_notes.sort(key=lambda note: (note.beat, note.pitch))
        return tuple(phrases), tuple(all_notes)

    def _realise_phrase(
        self,
        *,
        index: int,
        start: float,
        motif_id: int,
        transform: str,
        register_shift: int,
        density_scale: float,
        role: str,
    ) -> list[MelodyNote]:
        motif = self.motifs[motif_id]
        phrase_beats = float(self.phrase_bars * self.beats_per_bar)
        breath = 0.75
        notes: list[MelodyNote] = []
        previous_pitch: int | None = self._last_pitch

        for half in (0, 1):
            half_start = start + half * motif.beats
            if half_start >= start + phrase_beats - breath:
                break
            if half == 1 and role == "release" and self.rng.random() < 0.35:
                break
            local_transform = self._second_half_transform(transform, index) if half else transform
            onsets, degrees, durations = self._transform_motif(
                motif, local_transform, half, index
            )
            for note_index, (onset, degree, duration) in enumerate(
                zip(onsets, degrees, durations)
            ):
                beat = half_start + onset
                if beat >= start + phrase_beats - breath:
                    continue
                if beat >= self.form_beats - 1e-6:
                    continue
                chord = self._chord_at(beat)
                strong = self._is_strong(beat)
                target = self._target_pitch(beat, start, phrase_beats, register_shift)
                pitch, chord_tone = self._pick_pitch(
                    degree=degree,
                    chord=chord,
                    strong=strong,
                    target=target,
                    previous=previous_pitch,
                    recent=[note.pitch for note in notes[-2:]],
                    register_shift=register_shift,
                )
                previous_pitch = pitch
                velocity = self._velocity(
                    beat=beat,
                    start=start,
                    phrase_beats=phrase_beats,
                    strong=strong,
                    role=role,
                )
                length = max(0.25, min(2.0, duration * density_scale))
                length = min(length, max(0.25, start + phrase_beats - breath - beat))
                notes.append(
                    MelodyNote(
                        beat=round(beat, 4),
                        duration_beats=round(length, 4),
                        pitch=int(pitch),
                        velocity=int(velocity),
                        phrase=index,
                        motif=motif_id,
                        role=role,
                        strong_beat=strong,
                        chord_tone=chord_tone,
                        scale_degree=int(degree),
                    )
                )
        if not notes:
            chord = self._chord_at(start)
            pitch, chord_tone = self._pick_pitch(
                degree=0,
                chord=chord,
                strong=True,
                target=self.profile.register_low,
                previous=None,
                recent=[],
            )
            notes.append(
                MelodyNote(
                    beat=start,
                    duration_beats=1.0,
                    pitch=pitch,
                    velocity=78,
                    phrase=index,
                    motif=motif_id,
                    role=role,
                    strong_beat=True,
                    chord_tone=chord_tone,
                )
            )
        if notes:
            # The lead is monophonic: a long note must release before the next
            # onset, otherwise MIDI note-offs fight each other in the live
            # scheduler and the written score has overlapping lead voices.
            trimmed: list[MelodyNote] = []
            for index, note in enumerate(notes):
                if index + 1 < len(notes):
                    gap = notes[index + 1].beat - note.beat
                    if gap > 0.0 and note.duration_beats > gap:
                        note = dataclasses.replace(
                            note, duration_beats=round(gap, 4)
                        )
                trimmed.append(note)
            notes = trimmed
            self._last_pitch = notes[-1].pitch
        return notes

    @staticmethod
    def _second_half_transform(transform: str, phrase_index: int) -> str:
        options = {
            "none": ("sequence", "ornament"),
            "sequence": ("invert", "ornament"),
            "invert": ("fragment", "sequence"),
            "ornament": ("sequence", "fragment"),
            "augment": ("fragment", "sequence"),
            "fragment": ("sparse", "none"),
            "sparse": ("none", "sequence"),
        }
        choices = options.get(transform, ("sequence",))
        return choices[phrase_index % len(choices)]

    def _transform_motif(
        self,
        motif: _Motif,
        transform: str,
        half: int,
        phrase_index: int,
    ) -> tuple[list[float], list[int], list[float]]:
        onsets = list(motif.onsets)
        degrees = list(motif.degrees)
        durations = list(motif.durations)
        length = motif.beats

        if transform == "sequence":
            shift = 1 if (phrase_index + half) % 2 == 0 else -1
            degrees = [degree + shift for degree in degrees]
        elif transform == "invert":
            if degrees:
                pivot = degrees[0]
                degrees = [pivot - (degree - pivot) for degree in degrees]
        elif transform == "fragment":
            keep = max(2, int(round(len(onsets) * 0.62)))
            onsets, degrees, durations = onsets[:keep], degrees[:keep], durations[:keep]
        elif transform == "augment":
            onsets = [value * 1.25 for value in onsets]
            durations = [value * 1.3 for value in durations]
            keep = max(2, int(round(len(onsets) * 0.8)))
            onsets, degrees, durations = onsets[:keep], degrees[:keep], durations[:keep]
        elif transform == "sparse":
            onsets = onsets[::2] or onsets[:1]
            degrees = degrees[::2] or degrees[:1]
            durations = [value * 1.4 for value in (durations[::2] or durations[:1])]
        elif transform == "displace":
            onsets = [
                value + (0.25 if index % 2 else 0.0)
                for index, value in enumerate(onsets)
            ]
        elif transform == "ornament":
            extra_onsets: list[float] = []
            extra_degrees: list[int] = []
            extra_durations: list[float] = []
            for index in range(len(onsets) - 1):
                gap = onsets[index + 1] - onsets[index]
                if gap >= 0.75 and index < len(degrees) - 1:
                    extra_onsets.append(onsets[index] + gap / 2.0)
                    extra_degrees.append((degrees[index] + degrees[index + 1]) // 2)
                    extra_durations.append(max(0.25, gap / 3.0))
            triples = sorted(
                zip(
                    onsets + extra_onsets,
                    degrees + extra_degrees,
                    durations + extra_durations,
                ),
                key=lambda item: item[0],
            )
            onsets = [item[0] for item in triples]
            degrees = [item[1] for item in triples]
            durations = [item[2] for item in triples]

        # Keep the transformed cell inside the motif half and remove collisions.
        cleaned: list[tuple[float, int, float]] = []
        for onset, degree, duration in zip(onsets, degrees, durations):
            if onset < 0.0 or onset >= length - 0.6:
                continue
            cleaned.append((round(onset * 4.0) / 4.0, int(degree), float(duration)))
        cleaned.sort(key=lambda item: item[0])
        deduped: list[tuple[float, int, float]] = []
        for item in cleaned:
            if deduped and abs(item[0] - deduped[-1][0]) < 1e-6:
                continue
            deduped.append(item)
        if not deduped:
            deduped = [(0.0, degrees[0] if degrees else 0, 0.5)]
        return (
            [item[0] for item in deduped],
            [item[1] for item in deduped],
            [item[2] for item in deduped],
        )

    # -- pitch selection -------------------------------------------------
    def _chord_at(self, beat: float) -> HarmonyChord | None:
        for chord in self.chords:
            if chord.start_beat <= beat < chord.end_beat:
                return chord
        return self.chords[0] if self.chords else None

    @staticmethod
    def _is_strong(beat: float) -> bool:
        position = beat % 4.0
        return abs(position) < 1e-6 or abs(position - 2.0) < 1e-6

    def _target_pitch(
        self,
        beat: float,
        start: float,
        phrase_beats: float,
        register_shift: int,
    ) -> float:
        low = float(self.profile.register_low + register_shift)
        high = float(self.profile.register_high + register_shift)
        low = max(48.0, min(96.0, low))
        high = max(low + 4.0, min(100.0, high))
        t = min(1.0, max(0.0, (beat - start) / max(1.0, phrase_beats)))
        contour = self.profile.contour
        if contour == "ascending":
            value = low + (high - low) * t
        elif contour == "descending":
            value = high - (high - low) * t
        elif contour == "static":
            value = (low + high) / 2.0 + 0.12 * (high - low) * math.sin(2.0 * math.pi * t)
        elif contour == "arch":
            value = low + (high - low) * math.sin(math.pi * t)
        else:
            value = (low + high) / 2.0 + 0.42 * (high - low) * math.sin(
                2.0 * math.pi * (1.25 * t + 0.08)
            )
        return value

    def _pick_pitch(
        self,
        *,
        degree: int,
        chord: HarmonyChord | None,
        strong: bool,
        target: float,
        previous: int | None,
        recent: list[int],
        register_shift: int = 0,
    ) -> tuple[int, bool]:
        chord_pcs = set(chord.pitch_classes) if chord is not None else set()
        scale_pcs = set(self.scale_pcs)
        allowed = chord_pcs if strong and chord_pcs else chord_pcs | scale_pcs
        if not allowed:
            allowed = scale_pcs
        desired_pc = self.scale_pcs[degree % len(self.scale_pcs)]
        low = int(self.profile.register_low) - 2 + int(register_shift)
        high = int(self.profile.register_high) + 2 + int(register_shift)
        candidates = [
            pitch
            for pitch in range(max(0, low), min(127, high) + 1)
            if pitch % 12 in allowed
        ]
        if not candidates:
            candidates = [nearest_pitch(desired_pc, int(target), 0, 127)]

        center = (low + high) / 2.0
        scored: list[tuple[float, int]] = []
        for pitch in candidates:
            score = 0.0
            if pitch % 12 == desired_pc:
                score += 2.4
            if pitch % 12 in chord_pcs:
                score += 1.4
            score -= 0.26 * abs(pitch - target)
            score -= 0.018 * abs(pitch - center)
            if previous is not None:
                interval = abs(pitch - previous)
                score -= 0.32 * interval
                if interval > self.profile.max_leap:
                    score -= 5.0
                if interval == 0:
                    score -= 4.0
            if pitch in recent:
                score -= 0.8
            score += self.rng.uniform(0.0, 0.35)
            scored.append((score, pitch))
        scored.sort(reverse=True)

        best = scored[0][1]
        if previous is not None and abs(best - previous) > self.profile.max_leap:
            within = [
                (score, pitch)
                for score, pitch in scored
                if abs(pitch - previous) <= self.profile.max_leap
            ]
            if within:
                best = within[0][1]
        if best == previous:
            alternatives = [
                pitch
                for score, pitch in scored
                if pitch != previous and abs(pitch - previous) <= self.profile.max_leap
            ]
            if alternatives:
                best = alternatives[0]
        chord_tone = best % 12 in chord_pcs
        return int(best), bool(chord_tone)

    @staticmethod
    def _velocity(
        *,
        beat: float,
        start: float,
        phrase_beats: float,
        strong: bool,
        role: str,
    ) -> int:
        t = (beat - start) / max(1.0, phrase_beats)
        velocity = 78.0
        if strong:
            velocity += 8.0
        if 0.35 <= t <= 0.7:
            velocity += 5.0
        if role == "climax":
            velocity += 6.0
        if role == "release":
            velocity -= 8.0
        return int(max(48, min(116, round(velocity))))

    # -- variation / metrics ---------------------------------------------
    @staticmethod
    def _signature(notes: list[MelodyNote]) -> tuple:
        """Exact identity of a phrase: rhythm, durations and absolute degrees."""

        if not notes:
            return ()
        first = notes[0].beat
        return tuple(
            (
                round(note.beat - first, 3),
                round(note.duration_beats, 3),
                int(note.scale_degree),
            )
            for note in notes
        )

    @staticmethod
    def _rhythm_signature(notes: list[MelodyNote]) -> tuple:
        """Relative onset pattern; durations are a phrasing detail, not identity."""

        if not notes:
            return ()
        first = notes[0].beat
        return tuple(round(note.beat - first, 2) for note in notes)

    @staticmethod
    def _contour_signature(notes: list[MelodyNote]) -> tuple:
        return tuple(
            int(second.scale_degree - first.scale_degree)
            for first, second in zip(notes, notes[1:])
        )

    @classmethod
    def _similarity(cls, first: list[MelodyNote], second: list[MelodyNote]) -> float:
        """Perceptual similarity: shared rhythm and shared melodic contour."""

        if not first or not second:
            return 0.0
        rhythm = difflib.SequenceMatcher(
            None, cls._rhythm_signature(first), cls._rhythm_signature(second)
        ).ratio()
        contour = difflib.SequenceMatcher(
            None, cls._contour_signature(first), cls._contour_signature(second)
        ).ratio()
        return float(0.55 * rhythm + 0.45 * contour)

    def _force_variation(
        self, notes: list[MelodyNote], start: float, phrase_beats: float
    ) -> list[MelodyNote]:
        if not notes:
            return notes
        varied = list(notes)
        # Drop one non-structural note from the second half or displace it.
        candidates = [
            index
            for index, note in enumerate(varied)
            if note.beat > start + phrase_beats / 2.0 and not note.strong_beat
        ]
        if candidates:
            index = candidates[len(candidates) // 2]
            note = varied[index]
            chord = self._chord_at(note.beat)
            pitch, chord_tone = self._pick_pitch(
                degree=note.scale_degree + (1 if note.scale_degree % 2 == 0 else -1),
                chord=chord,
                strong=note.strong_beat,
                target=float(note.pitch) + (2 if note.pitch < 74 else -2),
                previous=varied[index - 1].pitch if index > 0 else None,
                recent=[n.pitch for n in varied[max(0, index - 2) : index]],
            )
            varied[index] = dataclasses.replace(
                note, pitch=pitch, chord_tone=chord_tone
            )
        else:
            varied[-1] = dataclasses.replace(
                varied[-1], beat=round(varied[-1].beat + 0.25, 4)
            )
        return varied

    def _metrics(self) -> dict:
        notes = list(self.notes)
        phrases = list(self.phrases)
        intervals = [
            abs(b.pitch - a.pitch) for a, b in zip(notes, notes[1:])
        ]
        repeated = sum(1 for a, b in zip(notes, notes[1:]) if a.pitch == b.pitch)
        strong = [note for note in notes if note.strong_beat]
        strong_chord = [note for note in strong if note.chord_tone]
        scale_hits = sum(1 for note in notes if note.pitch % 12 in set(self.scale_pcs))
        phrase_notes = [list(phrase.notes) for phrase in phrases]
        signatures = [self._signature(phrase.notes) for phrase in phrases]
        similarities = [
            self._similarity(a, b)
            for a, b in zip(phrase_notes, phrase_notes[1:])
        ]
        rhythm_cells = {
            tuple(round(n.duration_beats, 2) for n in phrase.notes) for phrase in phrases
        }
        bars_with_notes = {
            int(note.beat // self.beats_per_bar) for note in notes
        }
        return {
            "note_count": len(notes),
            "notes_per_bar": round(len(notes) / max(1, self.form_bars), 3),
            "phrase_count": len(phrases),
            "phrase_lengths": [phrase.bars for phrase in phrases],
            "phrase_similarity_mean": round(
                sum(similarities) / max(1, len(similarities)), 4
            ),
            "phrase_similarity_max": round(max(similarities, default=0.0), 4),
            "identical_consecutive_phrases": sum(
                1 for a, b in zip(signatures, signatures[1:]) if a == b and a
            ),
            "motif_returns": sum(
                1 for phrase in phrases if phrase.label in ("return", "answer")
            ),
            "unique_rhythm_cells": len(rhythm_cells),
            "pitch_min": min((note.pitch for note in notes), default=0),
            "pitch_max": max((note.pitch for note in notes), default=0),
            "pitch_range": max((note.pitch for note in notes), default=0)
            - min((note.pitch for note in notes), default=0),
            "interval_abs_mean": round(
                sum(intervals) / max(1, len(intervals)), 3
            ),
            "max_leap": max(intervals, default=0),
            "repeated_note_ratio": round(repeated / max(1, len(notes) - 1), 4),
            "chord_tone_ratio": round(
                sum(1 for note in notes if note.chord_tone) / max(1, len(notes)), 4
            ),
            "strong_beat_chord_tone_ratio": round(
                len(strong_chord) / max(1, len(strong)), 4
            ),
            "scale_conformity": round(scale_hits / max(1, len(notes)), 4),
            "syncopation_ratio": round(
                sum(1 for note in notes if abs(note.beat - round(note.beat)) > 1e-6)
                / max(1, len(notes)),
                4,
            ),
            "rest_bars": max(0, self.form_bars - len(bars_with_notes)),
            "chord_count": len(self.chords),
            "distinct_chords": len(Counter(chord.symbol for chord in self.chords)),
        }


def compose(
    seed: int,
    *,
    style: StylePreset | MelodicProfile | str | None = None,
    bpm: float = 70.0,
    form_bars: int = 64,
) -> Composition:
    """Build a reproducible composition for one session.

    ``style`` accepts a performance preset, a resolved melodic profile, or a
    free-form prompt.  The same seed and the same resolved profile always
    produce the same notes.
    """

    if isinstance(style, StylePreset):
        profile = style.melody or DEFAULT_MELODIC_PROFILE
        style_key = style.key
        style_label = style.label
    elif isinstance(style, MelodicProfile):
        profile = style
        style_key = style.key
        style_label = style.key
    else:
        profile = melodic_profile_for(style if isinstance(style, str) else None)
        style_key = profile.key
        style_label = profile.key

    if int(form_bars) <= 0:
        raise ValueError("form_bars must be positive")
    if float(bpm) <= 0.0:
        raise ValueError("bpm must be positive")

    composer = _Composer(
        int(seed), profile, bpm=float(bpm), form_bars=int(form_bars)
    )
    return Composition(
        seed=int(seed),
        style_key=style_key,
        style_label=style_label,
        profile=profile,
        bpm=float(bpm),
        beats_per_bar=composer.beats_per_bar,
        key_tonic=composer.key_tonic,
        key_mode=composer.key_mode,
        scale_pcs=composer.scale_pcs,
        chords=composer.chords,
        phrases=composer.phrases,
        notes=composer.notes,
        form_bars=composer.form_bars,
        metrics=composer._metrics(),
    )
