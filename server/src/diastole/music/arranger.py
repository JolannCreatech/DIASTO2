"""BPM-locked deterministic arranger for the composed session material.

The arranger walks the *musical beat clock* rather than wall time: each 40 ms
generation frame advances the beat by ``tempo * FRAME_SECONDS / 60``.  Notes
that fall inside the frame are placed at their exact sub-frame sample offset,
so the accompaniment is sample-accurate even though the clock is advanced in
frame-sized steps.

The form is generated once by :mod:`diastole.music.composition`.  Onsets are
bucketed by bar so a frame only visits the bars it crosses, even when the form
is long (64 bars by default).  If a session outlasts the form, the arranger
repeats it at the live tempo; the melody itself is not regenerated.

The heartbeat is *not* scheduled here.  It is rendered by the playback thread
from the current BPM, so it keeps beating even if MRT2 inference stalls.  The
arranger only emits the MIDI/percussion documentation for the timeline.
"""

from __future__ import annotations

import dataclasses
import math

from diastole.config import FRAME_SECONDS, ArrangementConfig
from diastole.music.material import HarmonyChord, LoopMaterial
from diastole.music.midi_render import arrangement_pattern
from diastole.music.styles import StylePreset


@dataclasses.dataclass(frozen=True)
class ArrangementEvent:
    """One deterministic accompaniment voice onset."""

    start_sample: int
    time: float
    # bass | ebass | punchbass | pad | sub | stab | arp | shimmer | lead |
    # hat | openhat | shaker | snare | clap | tom
    kind: str
    pitch: int
    duration: float
    velocity: int

    @property
    def end_time(self) -> float:
        return self.time + self.duration


@dataclasses.dataclass(frozen=True)
class DrumOnset:
    time: float
    note: int
    velocity: int


@dataclasses.dataclass(frozen=True)
class _Onset:
    beat: float
    kind: str
    pitch: int
    duration_beats: float
    velocity: int


_BUCKET_BEATS = 4.0


class Arranger:
    """Emit form-relative musical events against a live BPM clock."""

    def __init__(
        self,
        material: LoopMaterial,
        config: ArrangementConfig | None = None,
        *,
        sample_rate: int = 48_000,
    ) -> None:
        self.material = material
        self.config = config or ArrangementConfig()
        self.sample_rate = int(sample_rate)
        self.form_bars = max(
            1,
            int(
                round(
                    (material.loop_length_beats or 4.0 * self.config.form_bars)
                    / 4.0
                )
            ),
        )
        self.loop_beats = max(1.0, float(material.loop_length_beats) or 4.0 * self.form_bars)
        self._beat = 0.0
        self._style: StylePreset | None = None
        self._onsets = self._build_onsets()
        self._buckets = self._bucketise(self._onsets)
        self._bucket_count = max(1, int(round(self.loop_beats / _BUCKET_BEATS)))
        self._drum_beats = self._build_drum_beats()

    # -- material --------------------------------------------------------
    def _chord_at(self, rel_beat: float) -> HarmonyChord | None:
        return self.material.chord_at_beat(rel_beat)

    def _build_onsets(self) -> list[_Onset]:
        pattern = arrangement_pattern(
            self.material,
            self.config,
            bars=self.form_bars,
            include_kick=False,
        )
        return [
            _Onset(
                onset.beat,
                onset.kind,
                onset.pitch,
                onset.duration_beats,
                onset.velocity,
            )
            for onset in pattern
            if onset.kind != "kick"
        ]

    @staticmethod
    def _bucketise(onsets: list[_Onset]) -> dict[int, list[_Onset]]:
        buckets: dict[int, list[_Onset]] = {}
        for onset in onsets:
            index = int(max(0.0, onset.beat) // _BUCKET_BEATS)
            buckets.setdefault(index, []).append(onset)
        return buckets

    def _build_drum_beats(self) -> list[tuple[float, int, int]]:
        """Beat-relative heartbeat/backbeat documentation for the score."""

        cfg = self.config
        if not cfg.heartbeat:
            return []
        bpb = max(1, int(cfg.beats_per_bar))
        rows: list[tuple[float, int, int]] = []
        for bar in range(self.form_bars):
            for beat in range(bpb):
                abs_beat = float(bar * bpb + beat)
                accent = beat % max(1, cfg.accent_every) == 0
                rows.append((abs_beat, 36, 112 if accent else 92))
                if cfg.heartbeat_pattern == "heartbeat":
                    rows.append((abs_beat + 0.28, 38, 74 if accent else 60))
                if cfg.heartbeat_subdivision >= 2:
                    for sub in range(1, cfg.heartbeat_subdivision):
                        rows.append(
                            (
                                abs_beat + sub / cfg.heartbeat_subdivision,
                                42,
                                46 if accent else 38,
                            )
                        )
                if cfg.texture == "electronic" and cfg.percussion:
                    backbeats = (2,) if cfg.half_time else (1, 3)
                    if beat in backbeats:
                        rows.append((abs_beat, 39, 84 if beat == 3 else 78))
        rows.sort(key=lambda row: row[0])
        return rows

    # -- clock -----------------------------------------------------------
    @property
    def beat(self) -> float:
        return self._beat

    @property
    def onsets(self) -> int:
        return len(self._onsets)

    @property
    def style(self) -> StylePreset | None:
        return self._style

    def set_style(self, preset: StylePreset | None) -> None:
        """Remember the active pad for reporting.

        The audible instrument swap happens in the mixer, which applies the
        preset to every newly scheduled voice.  The arranger deliberately keeps
        the composed notes and rhythm unchanged so a pad click cannot restart
        the piece; only the timbre follows the new style.
        """

        self._style = preset

    def reset(self) -> None:
        self._beat = 0.0

    def update(
        self, audio_time: float, tempo_bpm: float
    ) -> tuple[list[ArrangementEvent], list[DrumOnset]]:
        """Return accompaniment events and drum documentation for one frame."""

        tempo = max(1.0, float(tempo_bpm))
        start_beat = self._beat
        delta = FRAME_SECONDS * tempo / 60.0
        end_beat = start_beat + delta
        sr = self.sample_rate
        events: list[ArrangementEvent] = []

        if delta > 0:
            first_bucket = int(max(0.0, start_beat) // _BUCKET_BEATS)
            last_bucket = int(max(0.0, end_beat) // _BUCKET_BEATS)
            seen: set[tuple[float, str, int]] = set()
            for bucket_index in range(first_bucket, last_bucket + 1):
                for onset in self._buckets.get(bucket_index % self._bucket_count, ()):
                    key = (onset.beat, onset.kind, onset.pitch)
                    if key in seen:
                        continue
                    seen.add(key)
                    # First occurrence at or after start_beat.
                    k = math.floor((start_beat - onset.beat) / self.loop_beats)
                    beat = onset.beat + k * self.loop_beats
                    while beat < start_beat - 1e-9:
                        beat += self.loop_beats
                    while beat < end_beat - 1e-9:
                        frac = min(1.0, max(0.0, (beat - start_beat) / delta))
                        time = audio_time + frac * FRAME_SECONDS
                        duration = onset.duration_beats * 60.0 / tempo
                        events.append(
                            ArrangementEvent(
                                start_sample=int(round(time * sr)),
                                time=time,
                                kind=onset.kind,
                                pitch=onset.pitch,
                                duration=duration,
                                velocity=onset.velocity,
                            )
                        )
                        beat += self.loop_beats

        drums: list[DrumOnset] = []
        if self._drum_beats and delta > 0:
            for rel_beat, note, velocity in self._drum_beats:
                k = math.floor((start_beat - rel_beat) / self.loop_beats)
                beat = rel_beat + k * self.loop_beats
                while beat < start_beat - 1e-9:
                    beat += self.loop_beats
                while beat < end_beat - 1e-9:
                    frac = min(1.0, max(0.0, (beat - start_beat) / delta))
                    drums.append(
                        DrumOnset(
                            audio_time + frac * FRAME_SECONDS, note, velocity
                        )
                    )
                    beat += self.loop_beats

        self._beat = end_beat
        return events, drums


# The old name is kept as an import-compatible alias for downstream scripts.
MidiArranger = Arranger
