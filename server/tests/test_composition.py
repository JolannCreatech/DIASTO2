"""Measurable tests for the session-seeded procedural composer.

The composer is deterministic but varied: the same seed reproduces a piece,
different seeds produce different keys, progressions and melodies, and every
style has a distinct melodic fingerprint.  These tests assert the musical
constraints that the runtime relies on rather than the exact notes.
"""

from __future__ import annotations

import json
from statistics import mean

import pytest

from diastole.music.composition import compose
from diastole.music.material import HarmonyChord
from diastole.music.styles import (
    DEFAULT_MELODIC_PROFILE,
    SPACIOUS_MELODIC_PROFILE,
    STYLE_BY_KEY,
    STYLE_PRESETS,
    melodic_profile_for,
)


def _pitches(composition) -> tuple[int, ...]:
    return tuple(note.pitch for note in composition.notes)


def test_same_seed_reproduces_the_same_piece() -> None:
    first = compose(1234, style="deep_house", bpm=70.0, form_bars=64)
    again = compose(1234, style="deep_house", bpm=70.0, form_bars=64)
    assert first.as_dict() == again.as_dict()
    assert first.cache_key() == again.cache_key()
    assert first.metrics == again.metrics


def test_different_seeds_produce_different_keys_and_melodies() -> None:
    pieces = [compose(seed, style="deep_house", form_bars=64) for seed in range(1, 13)]
    assert len({piece.key_name for piece in pieces}) >= 4
    assert len({piece.cache_key() for piece in pieces}) == len(pieces)
    assert len({_pitches(piece) for piece in pieces}) == len(pieces)

    for index, first in enumerate(pieces):
        for second in pieces[index + 1 :]:
            a, b = _pitches(first), _pitches(second)
            if first.key_name != second.key_name:
                continue
            common = min(len(a), len(b))
            changed = sum(1 for x, y in zip(a[:common], b[:common]) if x != y)
            assert changed >= max(1, common // 4)


def test_form_length_and_phrase_structure() -> None:
    for style in ("deep_house", "techno", "acoustic"):
        composition = compose(7, style=style, form_bars=64)
        assert composition.form_bars == 64
        assert composition.form_beats == 256.0
        phrase_bars = composition.profile.phrase_bars
        assert all(phrase.bars == phrase_bars for phrase in composition.phrases)
        assert len(composition.phrases) == 64 // phrase_bars
        assert composition.metrics["phrase_count"] == len(composition.phrases)
        assert composition.metrics["rest_bars"] >= 0
        assert composition.metrics["chord_count"] == 64

    # A shorter requested form is rounded to whole phrases, never below two.
    short = compose(3, style="techno", form_bars=20)
    assert short.form_bars == 20
    assert len(short.phrases) == 5


def test_chords_cover_every_bar_without_gaps() -> None:
    composition = compose(11, style="jazz", form_bars=32)
    chords = composition.chords
    assert all(isinstance(chord, HarmonyChord) for chord in chords)
    assert chords[0].start_beat == 0.0
    for previous, current in zip(chords, chords[1:]):
        assert previous.end_beat == current.start_beat
    material = composition.material
    for bar in range(composition.form_bars):
        chord = material.chord_at_beat(float(bar * 4))
        assert chord is not None
        assert chord.start_beat <= bar * 4 < chord.end_beat
    assert composition.metrics["distinct_chords"] >= 4


def test_strong_beats_are_chord_tones_and_melody_stays_in_key() -> None:
    for style in ("deep_house", "pop", "metal", "jazz", "ambient cinematic"):
        composition = compose(29, style=style, form_bars=64)
        material = composition.material
        for note in composition.notes:
            chord = material.chord_at_beat(note.beat)
            assert chord is not None
            if note.strong_beat:
                assert note.pitch % 12 in chord.pitch_classes
            else:
                assert note.pitch % 12 in (
                    set(composition.scale_pcs) | set(chord.pitch_classes)
                )
        assert composition.metrics["strong_beat_chord_tone_ratio"] == 1.0
        assert composition.metrics["scale_conformity"] >= 0.85


def test_style_profiles_cap_leaps_and_leave_breathing_room() -> None:
    for preset in STYLE_PRESETS:
        profile = preset.melody
        assert profile is not None
        composition = compose(5, style=preset, form_bars=64)
        assert composition.style_key == preset.key
        assert composition.profile == profile
        assert composition.metrics["max_leap"] <= profile.max_leap
        # Register shifts are intentional, so allow the schedule's range.
        low, high = profile.register_low - 6, profile.register_high + 8
        assert all(low <= note.pitch <= high for note in composition.notes)

        for phrase in composition.phrases:
            end = phrase.start_beat + phrase.bars * composition.beats_per_bar
            last = phrase.notes[-1]
            assert last.beat + last.duration_beats <= end
            assert end - (last.beat + last.duration_beats) >= 0.5
        # Metal is the deliberately relentless profile; everything else breathes.
        if preset.key != "metal":
            assert composition.metrics["rest_bars"] > 0


def test_style_changes_density_syncopation_and_register() -> None:
    seeds = (1, 2, 3)
    density = {
        preset.key: mean(
            compose(seed, style=preset, form_bars=64).metrics["notes_per_bar"]
            for seed in seeds
        )
        for preset in STYLE_PRESETS
    }
    syncopation = {
        preset.key: mean(
            compose(seed, style=preset, form_bars=64).metrics["syncopation_ratio"]
            for seed in seeds
        )
        for preset in STYLE_PRESETS
    }
    assert density["metal"] > density["acoustic"]
    assert density["techno"] > density["rnb"]
    assert syncopation["techno"] > syncopation["acoustic"]
    assert syncopation["jazz"] > syncopation["rock"]

    hip_hop = compose(3, style="hip_hop", form_bars=64)
    acoustic = compose(3, style="acoustic", form_bars=64)
    assert hip_hop.metrics["pitch_min"] < acoustic.metrics["pitch_min"]
    assert hip_hop.metrics["pitch_max"] < acoustic.metrics["pitch_max"]


def test_free_form_ambient_prompt_gets_the_spacious_profile() -> None:
    assert melodic_profile_for("ambient cinematic") is SPACIOUS_MELODIC_PROFILE
    assert melodic_profile_for(None) is DEFAULT_MELODIC_PROFILE
    assert melodic_profile_for("deep_house") is DEFAULT_MELODIC_PROFILE
    assert melodic_profile_for("techno") is STYLE_BY_KEY["techno"].melody

    spacious = compose(4, style="ambient cinematic", form_bars=64)
    metal = compose(4, style="metal", form_bars=64)
    assert spacious.profile == SPACIOUS_MELODIC_PROFILE
    assert spacious.metrics["rest_bars"] > metal.metrics["rest_bars"]
    assert spacious.metrics["note_count"] < metal.metrics["note_count"]


def test_motifs_return_without_identical_consecutive_phrases() -> None:
    composition = compose(31, style="deep_house", form_bars=64)
    metrics = composition.metrics
    assert metrics["identical_consecutive_phrases"] == 0
    assert metrics["phrase_similarity_max"] < 0.95
    assert metrics["motif_returns"] >= 2
    assert metrics["unique_rhythm_cells"] >= 4
    labels = [phrase.label for phrase in composition.phrases]
    assert labels.count("return") >= 1
    assert labels.count("answer") >= 2

    # The return is recognisable but transformed: it shares contour, not notes.
    statement = next(p for p in composition.phrases if p.label == "statement")
    returning = next(p for p in composition.phrases if p.label == "return")
    assert [n.pitch for n in statement.notes] != [n.pitch for n in returning.notes]
    assert statement.motif == returning.motif


def test_melody_is_ordered_and_notes_do_not_overlap_within_a_phrase() -> None:
    composition = compose(17, style="rnb", form_bars=64)
    beats = [note.beat for note in composition.notes]
    assert beats == sorted(beats)
    for phrase in composition.phrases:
        for current, following in zip(phrase.notes, phrase.notes[1:]):
            assert current.beat + current.duration_beats <= following.beat + 1e-9


def test_composition_is_json_safe_and_material_matches() -> None:
    composition = compose(99, style="rock", form_bars=32)
    encoded = json.loads(json.dumps(composition.as_dict()))
    assert encoded["seed"] == 99
    assert encoded["key"] == composition.key_name
    assert encoded["form_bars"] == 32
    assert len(encoded["notes"]) == len(composition.notes)
    material = composition.material
    assert material.seed == composition.seed
    assert material.form_bars == 32
    assert material.loop_length_beats == composition.form_beats
    assert material.key_name == composition.key_name
    assert material.theme == composition.notes
    assert material.sections == composition.phrases


def test_composer_rejects_impossible_form_lengths() -> None:
    with pytest.raises(ValueError):
        compose(1, style="deep_house", form_bars=0)
