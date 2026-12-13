"""Generated-conditioning tests (no model download needed)."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from diastole.config import ArrangementConfig, ReferenceConfig
from diastole.music.composition import compose
from diastole.music.reference import ReferenceMusic


def _material(seed: int = 11, style: str = "deep_house", form_bars: int = 16):
    return compose(seed, style=style, bpm=70.0, form_bars=form_bars).material


def _make_reference(tmp_path, *, seed: int = 11, **overrides) -> ReferenceMusic:
    settings = dict(
        style_clip_seconds=1.0,
        style_hop_seconds=0.5,
        style_speed=1.0,
        style_offset_seconds=0.0,
        prefill_excerpt_start=0.0,
        prefill_excerpt_seconds=1.0,
        style_mode="drift",
        text_style_blend=0.0,
    )
    settings.update(overrides)
    config = ReferenceConfig(
        cache_dir=tmp_path / "cache",
        render_cache=tmp_path / "render",
        render_seconds=2.0,
        **settings,
    )
    return ReferenceMusic(
        config,
        material=_material(seed),
        arrangement=ArrangementConfig(texture="electronic"),
    )


def test_generated_render_is_stereo_and_cached(tmp_path) -> None:
    ref = _make_reference(tmp_path)
    audio = ref.load_audio()
    assert audio.shape[1] == 2
    assert audio.shape[0] == pytest.approx(2.0 * 48000, rel=0.01)
    assert np.max(np.abs(audio)) > 0.05
    assert ref.duration == pytest.approx(2.0, rel=0.01)
    assert ref.info()["conditioning"] == "generated_composition"
    assert ref._render_path is not None and ref._render_path.exists()

    again = _make_reference(tmp_path)
    cached = again.load_audio()
    assert again._render_path == ref._render_path
    # The cache is PCM16, so compare with quantisation tolerance.
    assert np.allclose(audio, cached, atol=5e-5)


def test_pitch_profile_comes_from_the_composed_scale(tmp_path) -> None:
    material = _material()
    ref = _make_reference(tmp_path)
    profile = ref.pitch_profile()
    assert profile.source == f"composition:{material.seed}"
    assert profile.register_low == material.register_low
    assert profile.register_high == material.register_high
    scale = set(material.scale_pcs)
    assert all(profile.weights[pc] > 0.0 for pc in scale)
    assert profile.weights[material.key_tonic] > 0.0


def test_style_window_indices_injected(tmp_path) -> None:
    ref = _make_reference(tmp_path)
    ref.load_audio()
    # Inject a synthetic cache so this test never loads MusicCoCa.
    ref._style_tokens = np.arange(4 * 12, dtype=np.int32).reshape(4, 12)
    ref._style_starts = np.array([0.0, 0.5, 1.0, 1.5])
    assert ref.style_index_at(0.0) == 0
    assert ref.style_index_at(0.6) == 1
    assert ref.style_index_at(1.1) == 2
    # Session time cycles through the generated form.
    assert ref.style_index_at(ref.duration + 0.1) == 0
    window = ref.style_window_at(0.6)
    assert window["index"] == 1
    assert window["start_seconds"] == pytest.approx(0.5)
    assert window["tokens"] == list(range(12, 24))


def test_missing_style_cache_falls_back_to_mask(tmp_path) -> None:
    ref = _make_reference(tmp_path)
    ref.load_audio()
    # No style cache prepared: the runtime fallback must stay well-formed.
    assert ref.style_tokens_for_session(0.0) == [-1] * 12


def test_style_switch_changes_cache_key_and_activates(tmp_path) -> None:
    """A pad switch must repoint the cache and publish the new tokens atomically."""

    ref = _make_reference(tmp_path, style_mode="fixed", text_style_blend=0.8)
    original_path = ref.style_cache_path
    ref.set_text_style("acoustic guitar")
    assert ref.style_cache_path != original_path
    assert ref._style_tokens is None
    assert ref.config.text_style == "acoustic guitar"

    # Synthetic cache: the test never loads MusicCoCa.
    tokens = np.arange(4 * 12, dtype=np.int32).reshape(4, 12)
    starts = np.array([0.0, 0.5, 1.0, 1.5])
    np.savez(ref.style_cache_path, tokens=tokens, starts=starts)
    assert np.array_equal(ref.activate_style("acoustic guitar"), tokens)
    assert np.array_equal(ref.style_tokens, tokens)
    assert np.allclose(ref._style_starts, starts)


def test_style_cache_path_for_matches_activation_without_mutating(tmp_path) -> None:
    ref = _make_reference(
        tmp_path,
        text_style="dark minimal techno",
        text_style_blend=0.5,
    )
    before = dataclasses.asdict(ref.config)
    assert ref.style_cache_path_for("dark minimal techno") == ref.style_cache_path
    assert ref.style_cache_path_for("acoustic guitar") != ref.style_cache_path
    # Querying another style must not repoint the active cache.
    assert dataclasses.asdict(ref.config) == before
    assert ref.style_cache_path_for("acoustic guitar") == (
        _make_reference(
            tmp_path,
            text_style="acoustic guitar",
            text_style_blend=0.5,
        ).style_cache_path
    )


def test_render_texture_and_seed_change_conditioning_identity(tmp_path) -> None:
    config = ReferenceConfig(
        cache_dir=tmp_path / "cache",
        render_cache=tmp_path / "render",
        render_seconds=2.0,
        style_mode="drift",
        text_style_blend=0.0,
    )
    electronic = ReferenceMusic(
        config,
        material=_material(),
        arrangement=ArrangementConfig(texture="electronic"),
    )
    acoustic = ReferenceMusic(
        config,
        material=_material(),
        arrangement=ArrangementConfig(texture="acoustic"),
    )
    other_seed = ReferenceMusic(
        config,
        material=_material(seed=12),
        arrangement=ArrangementConfig(texture="electronic"),
    )
    assert electronic.style_cache_path != acoustic.style_cache_path
    assert electronic.prefill_tokens_cache_path != acoustic.prefill_tokens_cache_path
    assert electronic.style_cache_path != other_seed.style_cache_path
    assert (
        electronic.prefill_tokens_cache_path
        != other_seed.prefill_tokens_cache_path
    )

    half_time = ReferenceMusic(
        config,
        material=_material(),
        arrangement=ArrangementConfig(texture="electronic", half_time=True),
    )
    assert half_time.style_cache_path != electronic.style_cache_path
    assert half_time.prefill_tokens_cache_path != electronic.prefill_tokens_cache_path


def test_reference_without_material_fails_loudly(tmp_path) -> None:
    ref = ReferenceMusic(ReferenceConfig(cache_dir=tmp_path))
    with pytest.raises(RuntimeError):
        ref.load_audio()
    with pytest.raises(RuntimeError):
        ref.prepare_style_tokens()


class _FakeMusicCoCa:
    """Minimal stand-in for the embedding/tokenizer surface used by ReferenceMusic."""

    def __init__(self) -> None:
        self.text_calls = 0

    def embed(self, source, use_mapper=False, seed=0):  # noqa: ANN001
        if use_mapper:
            self.text_calls += 1
            return np.linspace(0.1, 0.3, 16, dtype=np.float64)
        return np.tile(np.linspace(0.2, 0.4, 16, dtype=np.float64), (4, 1))

    def tokenize(self, embeddings):  # noqa: ANN001
        return np.tile(np.arange(12, dtype=np.int32), (embeddings.shape[0], 1))


def test_style_tokens_are_built_from_audio_and_text(tmp_path) -> None:
    ref = _make_reference(
        tmp_path,
        text_style="dark minimal techno",
        text_style_blend=0.5,
    )
    model = _FakeMusicCoCa()
    windows = np.tile(np.linspace(0.2, 0.4, 16, dtype=np.float64), (4, 1))
    embeddings = windows[np.newaxis, ...]
    tokens = ref.prepare_style_tokens(model=model, audio_embeddings=embeddings)
    assert tokens.shape == (4, 12)
    assert ref.style_cache_path.exists()
    assert model.text_calls == 1

    cached = _make_reference(
        tmp_path,
        text_style="dark minimal techno",
        text_style_blend=0.5,
    )
    again = cached.prepare_style_tokens(model=model, audio_embeddings=embeddings)
    assert np.array_equal(tokens, again)
    # The second read came from disk, not from the text mapper.
    assert model.text_calls == 1


def test_info_reports_seed_key_and_render(tmp_path) -> None:
    material = _material()
    ref = _make_reference(tmp_path)
    ref.load_audio()
    info = ref.info()
    assert info["seed"] == material.seed
    assert info["key"] == material.key_name
    assert info["form_bars"] == material.form_bars
    assert info["theme_notes"] == len(material.theme)
    assert info["rendered_audio"].endswith(".wav")
    assert info["pitch_profile"]["source"] == f"composition:{material.seed}"


def test_identity_carries_composition_and_render_settings(tmp_path) -> None:
    ref = _make_reference(tmp_path)
    identity = ref.info()["identity"]
    assert "seed=" in identity
    assert "render=2.0" in identity
    assert "texture=electronic" in identity
    assert "harmonic=2" in identity
    assert "timbre=default" in identity
    deserialised = dataclasses.asdict(ref.config)
    assert deserialised["render_seconds"] == 2.0


def test_launch_timbre_is_part_of_the_conditioning_identity(tmp_path) -> None:
    """Two launch styles render different audio and must not share caches."""

    config = ReferenceConfig(
        cache_dir=tmp_path / "cache",
        render_cache=tmp_path / "render",
        render_seconds=2.0,
        style_mode="drift",
        text_style_blend=0.0,
    )
    arrangement = ArrangementConfig(texture="electronic")
    techno = ReferenceMusic(
        dataclasses.replace(config, text_style="techno"),
        material=_material(),
        arrangement=arrangement,
    )
    acoustic = ReferenceMusic(
        dataclasses.replace(config, text_style="acoustic"),
        material=_material(),
        arrangement=arrangement,
    )
    assert techno.style_cache_path != acoustic.style_cache_path
    assert techno.prefill_tokens_cache_path != acoustic.prefill_tokens_cache_path

    techno.load_audio()
    acoustic.load_audio()
    assert techno._render_path != acoustic._render_path
    assert techno._render_path.name != acoustic._render_path.name


def test_pad_switch_keeps_the_launch_render_and_prefill_identity(tmp_path) -> None:
    ref = _make_reference(
        tmp_path,
        text_style="techno",
        text_style_blend=0.8,
    )
    identity = ref._identity
    prefill = ref.prefill_tokens_cache_path
    render_timbre = ref._render_timbre
    assert render_timbre is not None and render_timbre.key == "techno"

    ref.set_text_style("acoustic")
    # Pads relabel the text embedding, not the fixed conditioning render.
    assert ref._identity == identity
    assert ref.prefill_tokens_cache_path == prefill
    assert ref._render_timbre is render_timbre
    assert ref.style_cache_path_for("acoustic") == ref.style_cache_path
    assert ref.style_cache_path_for("techno") != ref.style_cache_path


def test_harmonic_rhythm_changes_the_conditioning_identity(tmp_path) -> None:
    config = ReferenceConfig(
        cache_dir=tmp_path / "cache",
        render_cache=tmp_path / "render",
        render_seconds=2.0,
        style_mode="drift",
        text_style_blend=0.0,
    )
    sparse = ReferenceMusic(
        config,
        material=_material(),
        arrangement=ArrangementConfig(
            texture="electronic", harmonic_rhythm_beats=2
        ),
    )
    dense = ReferenceMusic(
        config,
        material=_material(),
        arrangement=ArrangementConfig(
            texture="electronic", harmonic_rhythm_beats=4
        ),
    )
    assert sparse.style_cache_path != dense.style_cache_path
    assert sparse.prefill_tokens_cache_path != dense.prefill_tokens_cache_path
