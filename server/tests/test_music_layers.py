"""Tests for the musical layers: composition render, arranger, synths, mixer.

These are deliberately model-free: procedural composition, offline rendering,
the BPM-locked arranger, the real-time synths and the mixer all run on CPU.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from diastole.audio.mixer import (
    DownwardExpander,
    LayerFilter,
    LayerMixer,
    Limiter,
    RealtimeLayers,
    SmoothedGain,
)
from diastole.audio.synth import (
    AccompanimentSynth,
    HeartbeatSynth,
    extreme_tempo_factor,
    voice_end_fade,
)
from diastole.config import HISTORICAL_MIDI, ArrangementConfig, MixConfig
from diastole.music.arranger import Arranger
from diastole.music.composition import compose
from diastole.music.midi_analysis import analyze_midi
from diastole.music.midi_render import (
    arrangement_pattern,
    electronic_pattern,
    load_or_render,
    render_arrangement,
    render_voice,
)
from diastole.music.styles import STYLE_BY_KEY


def _material(seed: int = 5, style: str = "deep_house", form_bars: int = 16):
    return compose(seed, style=style, bpm=70.0, form_bars=form_bars).material


def test_midi_analysis_remains_available_for_historical_analysis() -> None:
    """The transcription is no longer a runtime input, but stays auditable."""

    if not HISTORICAL_MIDI.exists():
        pytest.skip("historical transcription is not checked out")
    analysis = analyze_midi(HISTORICAL_MIDI)
    assert analysis.key_name == "Eb major"
    assert abs(analysis.bpm - 120.0) < 1e-6
    assert analysis.duration_beats > 300
    assert len(analysis.chords) > 20
    assert len(analysis.theme) > 10


def test_composition_material_and_render_are_deterministic(tmp_path) -> None:
    material = _material()
    assert material.loop_length_beats == 64.0
    assert material.chords
    assert material.theme

    kwargs = dict(seconds=4.0, sample_rate=8000, seed=3)
    a = render_arrangement(material, **kwargs)
    b = render_arrangement(material, **kwargs)
    assert a.shape == (4 * 8000, 2)
    assert a.dtype == np.float32
    assert np.max(np.abs(a)) > 0.1
    assert np.max(np.abs(a)) <= 1.0
    assert np.array_equal(a, b)

    audio, path = load_or_render(
        material,
        seconds=2.0,
        sample_rate=8000,
        directory=tmp_path,
    )
    assert path.exists()
    assert audio.shape == (2 * 8000, 2)


def test_render_voice_shapes_and_decay() -> None:
    for kind in (
        "bass",
        "pad",
        "lead",
        "ebass",
        "punchbass",
        "arp",
        "shimmer",
        "stab",
        "sub",
        "kick",
        "snare",
        "hat",
        "openhat",
        "shaker",
        "tom",
        "clap",
    ):
        wave = render_voice(kind, 60, 0.25, 0.8, 8000)
        assert wave.dtype == np.float32
        assert wave.shape == (2000,)
        assert np.max(np.abs(wave)) > 0.0


def test_percussion_voices_are_level_calibrated() -> None:
    # Raw layered drums used to peak 5-10x above the bass, which made the mix
    # limiter pump on every backbeat.  Each kind now has a calibrated ceiling,
    # while velocity still scales the hit linearly.
    for kind, pitch in (
        ("kick", 36),
        ("snare", 38),
        ("clap", 39),
        ("hat", 42),
        ("openhat", 46),
        ("shaker", 70),
        ("tom", 45),
    ):
        loud = render_voice(kind, pitch, 0.25, 1.0, 48000)
        soft = render_voice(kind, pitch, 0.25, 0.5, 48000)
        loud_peak = float(np.max(np.abs(loud)))
        soft_peak = float(np.max(np.abs(soft)))
        assert 0.0 < loud_peak <= 1.0
        # Same waveform shape, so half velocity is exactly half the peak.
        assert abs(soft_peak / loud_peak - 0.5) < 1e-3


def test_style_timbre_changes_the_instrument_and_keeps_the_level() -> None:
    # A style pad must change what the listener hears, not just the MRT2 prompt.
    plain = render_voice("stab", 60, 0.3, 0.8, 48000)
    metal = render_voice(
        "stab", 60, 0.3, 0.8, 48000, timbre=STYLE_BY_KEY["metal"]
    )
    acoustic = render_voice(
        "stab", 60, 0.3, 0.8, 48000, timbre=STYLE_BY_KEY["acoustic"]
    )
    assert not np.allclose(plain, metal)
    assert not np.allclose(metal, acoustic)
    base_peak = float(np.max(np.abs(plain)))
    for wave in (metal, acoustic):
        peak = float(np.max(np.abs(wave)))
        assert 0.5 < peak / base_peak < 1.5


def test_style_palette_reaches_the_accompaniment_and_percussion_buses() -> None:
    layers = RealtimeLayers()
    preset = STYLE_BY_KEY["acoustic"]
    layers.set_style_preset(preset)
    assert layers.style is preset
    layers.add_accompaniment(0, "stab", 60, 0.2, 0.8)
    layers.add_accompaniment(0, "snare", 38, 0.1, 0.8)
    # The preset swaps a stab for a plucked lead and a snare for a tom, while
    # the heartbeat synth and the mixer gains are untouched.
    assert layers.accompaniment.pending == 1
    assert layers.percussion.pending == 1
    assert layers.mixer.config.heartbeat_gain == layers.mix_config.heartbeat_gain
    assert layers.heartbeat.bpm == 60.0


def test_arrangement_pattern_uses_the_composed_harmony() -> None:
    material = _material()
    pattern = electronic_pattern(material, ArrangementConfig(), bars=8)
    roots = {chord.root for chord in material.chords}
    bass_pcs = {onset.pitch % 12 for onset in pattern if onset.kind == "ebass"}
    fifth_pcs = {(root + 7) % 12 for root in roots}
    seventh_pcs = {(root + 10) % 12 for root in roots}
    assert bass_pcs <= roots | fifth_pcs | seventh_pcs
    assert {onset.kind for onset in pattern} >= {
        "snare",
        "clap",
        "hat",
        "shaker",
        "tom",
        "ebass",
        "punchbass",
        "stab",
        "sub",
        "lead",
    }


def test_mrt2_noise_gate_reduces_only_the_quiet_bed() -> None:
    sample_rate = 8000
    t = np.arange(sample_rate, dtype=np.float64) / sample_rate
    loud = (0.3 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    quiet = (0.003 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    loud_out = DownwardExpander(
        -38.0, 2.0, sample_rate, release_seconds=0.05
    ).process(loud[:, None])[:, 0]
    quiet_out = DownwardExpander(
        -38.0, 2.0, sample_rate, release_seconds=0.05
    ).process(quiet[:, None])[:, 0]
    # Active atmosphere passes almost untouched.
    assert float(np.sqrt(np.mean(loud_out**2))) > 0.20
    # The quiet bed is attenuated by roughly the expansion ratio.
    quiet_rms = float(np.sqrt(np.mean(quiet**2)))
    assert float(np.sqrt(np.mean(quiet_out**2))) < 0.25 * quiet_rms
    assert float(np.sqrt(np.mean(quiet_out**2))) > 0.05 * quiet_rms


def test_electronic_render_is_deterministic_and_percussive(tmp_path) -> None:
    material = _material()
    kwargs = dict(seconds=4.0, sample_rate=8000, seed=3)
    electronic = render_arrangement(
        material,
        config=ArrangementConfig(texture="electronic", percussion=True),
        **kwargs,
    )
    acoustic = render_arrangement(
        material, config=ArrangementConfig(texture="acoustic"), **kwargs
    )
    again = render_arrangement(
        material,
        config=ArrangementConfig(texture="electronic", percussion=True),
        **kwargs,
    )
    assert np.array_equal(electronic, again)
    assert not np.array_equal(electronic, acoustic)
    assert electronic.shape == (4 * 8000, 2)
    assert float(np.max(np.abs(electronic))) > 0.1

    # The two textures must use different cache files and conditioning audio.
    _, e_path = load_or_render(
        material, seconds=2.0, sample_rate=8000,
        config=ArrangementConfig(texture="electronic"), directory=tmp_path,
    )
    _, a_path = load_or_render(
        material, seconds=2.0, sample_rate=8000,
        config=ArrangementConfig(texture="acoustic"), directory=tmp_path,
    )
    assert e_path != a_path


def test_heartbeat_lowpass_tames_high_frequencies() -> None:
    sample_rate = 8000
    bright = HeartbeatSynth(
        sample_rate,
        ArrangementConfig(
            heartbeat_lowpass_hz=0.0, heartbeat_drive=1.0, heartbeat_decay_scale=1.0
        ),
    )
    warm = HeartbeatSynth(
        sample_rate,
        ArrangementConfig(
            heartbeat_lowpass_hz=135.0, heartbeat_drive=1.4, heartbeat_decay_scale=1.35
        ),
    )
    for synth in (bright, warm):
        synth.set_bpm(60.0)
    bright_audio = np.concatenate([bright.render(i, 400) for i in range(0, 8000, 400)])
    warm_audio = np.concatenate([warm.render(i, 400) for i in range(0, 8000, 400)])
    assert np.max(np.abs(warm_audio)) > 0.01

    def high_ratio(x: np.ndarray) -> float:
        spectrum = np.abs(np.fft.rfft(x.astype(np.float64)))
        freqs = np.fft.rfftfreq(x.size, 1.0 / sample_rate)
        total = float(np.sum(spectrum**2))
        high = float(np.sum(spectrum[freqs > 300.0] ** 2))
        return high / max(1e-12, total)

    assert high_ratio(warm_audio) < 0.25 * high_ratio(bright_audio)


def test_electronic_arranger_adds_percussion_and_the_lead() -> None:
    material = _material()
    arranger = Arranger(
        material,
        ArrangementConfig(texture="electronic", percussion=True),
        sample_rate=8000,
    )
    kinds = {onset.kind for onset in arranger._onsets}
    assert {"ebass", "punchbass", "stab", "sub", "hat", "openhat", "shaker", "tom", "snare", "clap"} <= kinds
    assert "lead" in kinds
    assert "kick" not in kinds  # the heartbeat owns the low pulse live

    no_percussion = Arranger(
        material,
        ArrangementConfig(texture="electronic", percussion=False),
        sample_rate=8000,
    )
    assert not ({"hat", "snare", "clap", "tom"} & {o.kind for o in no_percussion._onsets})


def _bar_onsets(pattern, bar: int):
    return [o for o in pattern if bar * 4.0 <= o.beat < (bar + 1) * 4.0]


def test_electronic_pattern_layers_over_eight_bars() -> None:
    material = _material()
    pattern = electronic_pattern(material, ArrangementConfig(), bars=8)

    kinds = [{o.kind for o in _bar_onsets(pattern, bar)} for bar in range(8)]
    assert {"snare", "clap", "hat", "ebass", "punchbass", "stab", "sub"} <= kinds[0]
    assert not ({"shaker", "arp", "openhat", "tom"} & kinds[0])
    assert {"shaker", "arp"} <= kinds[2]
    assert "openhat" not in kinds[2]
    assert {"openhat", "tom"} <= kinds[4]

    counts = [len(_bar_onsets(pattern, bar)) for bar in range(8)]
    assert counts[2] > counts[0]
    assert counts[4] > counts[2]
    # The last bar of a phrase is a fill, not a drop in energy.
    snares = [
        sum(o.kind == "snare" for o in _bar_onsets(pattern, bar)) for bar in range(8)
    ]
    assert snares[7] > snares[6]
    assert "kick" not in {o.kind for o in pattern}

    # The conditioning render still gets a complete four-on-the-floor kick.
    rendered = electronic_pattern(
        material, ArrangementConfig(), bars=1, include_kick=True
    )
    assert sum(o.kind == "kick" for o in rendered) == 4


def test_half_time_moves_the_backbeat_to_beat_three() -> None:
    material = _material()
    normal = electronic_pattern(material, ArrangementConfig(), bars=1)
    half = electronic_pattern(material, ArrangementConfig(half_time=True), bars=1)

    normal_snares = sorted(o.beat for o in normal if o.kind == "snare")
    half_snares = sorted(o.beat for o in half if o.kind == "snare")
    assert 1.0 in normal_snares and 3.0 in normal_snares
    assert half_snares == [2.0]

    # The slower feel doubles the hat spacing and adds a heavier lift later.
    later = electronic_pattern(
        material, ArrangementConfig(half_time=True), bars=6
    )
    assert any(o.kind == "openhat" for o in _bar_onsets(later, 4))


def test_heartbeat_has_no_default_tick_and_organic_variants() -> None:
    dry = HeartbeatSynth(8000, ArrangementConfig(heartbeat_subdivision=0))
    offsets = [kind for _, kind in dry._pattern_offsets()]
    assert offsets == ["lub", "dub"]
    assert not any(kind == "tick" for kind in offsets)

    ticked = HeartbeatSynth(8000, ArrangementConfig(heartbeat_subdivision=2))
    assert "tick" in [kind for _, kind in ticked._pattern_offsets()]

    organic = HeartbeatSynth(8000, ArrangementConfig(heartbeat_organic=0.08))
    assert len(organic._lub_variants) == 4
    assert not np.array_equal(organic._lub_variants[0], organic._lub_variants[1])

    flat = HeartbeatSynth(8000, ArrangementConfig(heartbeat_organic=0.0))
    assert len(flat._lub_variants) == 1

    # Variation must stay deterministic for the same beat position.
    a = HeartbeatSynth(8000, ArrangementConfig(heartbeat_organic=0.08))
    b = HeartbeatSynth(8000, ArrangementConfig(heartbeat_organic=0.08))
    for synth in (a, b):
        synth.set_bpm(75.5)
    assert np.array_equal(
        a.render(0, 8000), b.render(0, 8000)
    )


def test_heartbeat_tail_is_preserved_across_blocks() -> None:
    # Regression: rendering in 20 ms blocks must equal one large render.  The
    # live pulse used to lose most of its decay at every block boundary, which
    # made it thin and clicky even though the timing was correct.
    config = ArrangementConfig(
        heartbeat_subdivision=0,
        heartbeat_organic=0.08,
        heartbeat_lowpass_hz=140.0,
        heartbeat_drive=1.20,
        heartbeat_decay_scale=1.35,
    )
    sample_rate = 8000
    frames = sample_rate * 2

    one_shot = HeartbeatSynth(sample_rate, config)
    one_shot.set_bpm(75.5)
    expected = one_shot.render(0, frames)

    blockwise = HeartbeatSynth(sample_rate, config)
    blockwise.set_bpm(75.5)
    chunks = [
        blockwise.render(i, min(160, frames - i))
        for i in range(0, frames, 160)
    ]
    actual = np.concatenate(chunks)
    assert np.allclose(expected, actual, atol=1e-6)

    # The decay must survive: a truncated heartbeat has far less RMS.
    expected_rms = float(np.sqrt(np.mean(expected**2)))
    assert expected_rms > 0.15
    assert abs(float(np.sqrt(np.mean(actual**2))) - expected_rms) < 1e-6

    # Reset drops any pending tail so a new session starts cleanly.
    blockwise.reset()
    assert blockwise._tail.size == 0


def test_arranger_is_beat_locked() -> None:
    material = _material()
    arranger = Arranger(material, ArrangementConfig(mode="hybrid"), sample_rate=8000)
    assert arranger.loop_beats == 64.0

    # 4 s at 60 BPM advances exactly 4 beats; 4 s at 120 BPM advances 8.
    for bpm, expected in ((60.0, 4.0), (120.0, 8.0)):
        arranger.reset()
        events = 0
        for frame in range(100):
            batch, _ = arranger.update(frame * 0.04, bpm)
            events += len(batch)
        assert abs(arranger.beat - expected) < 1e-6
        assert events > 0

    # Events carry sample-accurate starts and positive durations.
    arranger.reset()
    batch, drums = arranger.update(0.0, 60.0)
    for event in batch:
        assert event.start_sample >= 0
        assert event.duration > 0.0
        assert 0 < event.velocity <= 127
    assert drums  # heartbeat documentation exists


def test_heartbeat_stays_bpm_exact_and_independent() -> None:
    for bpm, seconds, expected in ((60.0, 2.0, 2), (120.0, 2.0, 4)):
        synth = HeartbeatSynth(8000, ArrangementConfig(heartbeat=True))
        synth.set_bpm(bpm)
        total = 0
        for start in range(0, 2 * 8000, 800):
            block = synth.render(start, 800)
            assert block.shape == (800,)
            total += int(np.count_nonzero(block))
        assert synth.beat_events == expected
        assert total > 0

    silent = HeartbeatSynth(8000, ArrangementConfig(heartbeat=False))
    silent.set_bpm(120.0)
    assert not np.any(silent.render(0, 8000))
    assert silent.beat_events == 0


def test_accompaniment_synth_schedules_voices() -> None:
    synth = AccompanimentSynth(8000)
    synth.add(0, "bass", 48, 0.5, 0.9)
    first = synth.render(0, 1000)
    assert np.count_nonzero(first) > 0
    # The tail still has energy after the first block.
    assert np.count_nonzero(synth.render(1000, 1000)) > 0
    synth.clear()
    assert synth.pending == 0


def test_mixer_gains_limiter_and_reference() -> None:
    config = MixConfig(
        heartbeat_gain=0.5,
        accompaniment_gain=0.0,
        mrt2_gain=0.5,
        master_gain=1.0,
        reference_gain=0.0,
        ducking=0.0,
        mrt2_filter=False,
    )
    mixer = LayerMixer(config, sample_rate=8000)
    frames = 800
    mrt2 = np.full((frames, 2), 0.3, dtype=np.float32)
    heart = np.full(frames, 0.3, dtype=np.float32)
    accomp = np.full(frames, 0.3, dtype=np.float32)
    out = mixer.process(mrt2, heart, accomp)
    assert out.shape == (frames, 2)
    assert np.all(np.abs(out) <= 1.0)
    # 0.3*0.5 + 0.3*0.5, both smoothed from their targets.
    assert abs(float(out[-1, 0]) - 0.3) < 0.02

    # A loud sum must be limited rather than clipped abruptly.
    loud = mixer.process(
        np.full((frames, 2), 2.0, dtype=np.float32),
        np.zeros(frames, dtype=np.float32),
        np.zeros(frames, dtype=np.float32),
    )
    assert np.all(np.abs(loud) <= 1.0)
    assert mixer.limiter.reductions > 0

    ref = np.full((frames, 2), 0.2, dtype=np.float32)
    mixer.set_reference(ref)
    out = mixer.process(mrt2, np.zeros(frames), np.zeros(frames))
    assert out.shape == (frames, 2)


def test_mixer_has_independent_unducked_percussion_bus() -> None:
    config = MixConfig(
        heartbeat_gain=0.0,
        accompaniment_gain=0.0,
        percussion_gain=0.5,
        mrt2_gain=0.0,
        master_gain=1.0,
        ducking=1.0,
        duck_percussion=1.0,
        mrt2_filter=False,
    )
    mixer = LayerMixer(config, sample_rate=8000)
    frames = 800
    zeros = np.zeros(frames, dtype=np.float32)
    perc = np.full(frames, 0.3, dtype=np.float32)
    out = mixer.process(
        np.zeros((frames, 2), dtype=np.float32),
        zeros,
        zeros,
        percussion=perc,
    )
    # The percussion bus is loud and is not sidechained by the heartbeat.
    assert abs(float(out[0, 0]) - 0.15) < 0.01


def test_percussion_ducks_mrt2_but_not_itself() -> None:
    config = MixConfig(
        heartbeat_gain=0.0,
        accompaniment_gain=0.0,
        percussion_gain=0.0,
        mrt2_gain=1.0,
        master_gain=1.0,
        ducking=0.0,
        duck_percussion=1.0,
        mrt2_filter=False,
    )
    frames = 8000
    mrt2 = np.full((frames, 2), 0.3, dtype=np.float32)
    heart = np.zeros(frames, dtype=np.float32)
    accomp = np.zeros(frames, dtype=np.float32)

    clean = LayerMixer(config, sample_rate=8000).process(mrt2, heart, accomp)
    hit = np.zeros(frames, dtype=np.float32)
    hit[0] = 0.6
    ducked = LayerMixer(config, sample_rate=8000).process(
        mrt2, heart, accomp, percussion=hit
    )
    assert float(np.mean(np.abs(ducked[:50]))) < 0.5 * float(
        np.mean(np.abs(clean[:50]))
    )
    # The atmosphere recovers between hits.
    assert float(ducked[-1, 0]) > 0.25


def test_realtime_layers_route_percussion_to_its_own_bus() -> None:
    layers = RealtimeLayers(
        MixConfig(percussion_gain=0.85),
        ArrangementConfig(texture="electronic", percussion=True),
        sample_rate=8000,
    )
    layers.add_accompaniment(0, "snare", 38, 0.10, 0.8)
    layers.add_accompaniment(0, "ebass", 38, 0.30, 0.8)
    stats = layers.stats()
    assert stats["pending_percussion_voices"] == 1
    assert stats["pending_voices"] == 2
    assert stats["percussion_gain"] == 0.85


def test_layer_filter_band_limits_the_mrt2_layer() -> None:
    sample_rate = 8000
    filt = LayerFilter(sample_rate, highpass_hz=150.0, lowpass_hz=1200.0)
    t = np.arange(sample_rate, dtype=np.float64) / sample_rate
    low = np.sin(2.0 * np.pi * 40.0 * t)
    mid = np.sin(2.0 * np.pi * 600.0 * t)
    high = np.sin(2.0 * np.pi * 3000.0 * t)

    def rms(x: np.ndarray) -> float:
        return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))

    assert rms(filt.process(low[:, None])) < 0.08
    mid_out = filt.process(mid[:, None])
    assert rms(mid_out) > 0.5
    assert rms(filt.process(high[:, None])) < 0.08

    # Filter state is continuous across blocks: a split signal matches whole.
    whole = LayerFilter(sample_rate, 150.0, 1200.0)
    chunks = LayerFilter(sample_rate, 150.0, 1200.0)
    signal = (low + mid + high)[:, None]
    expected = whole.process(signal)
    actual = np.concatenate(
        [chunks.process(signal[:4000]), chunks.process(signal[4000:])], axis=0
    )
    assert np.allclose(expected, actual, atol=1e-5)


def test_mixer_band_limits_mrt2_by_default() -> None:
    mixer = LayerMixer(MixConfig(), sample_rate=8000)
    assert mixer.mrt2_filter is not None
    # A DC input is removed by the high-pass; the heartbeat still passes.
    frames = 800
    mrt2 = np.full((frames, 2), 0.3, dtype=np.float32)
    heart = np.zeros(frames, dtype=np.float32)
    out = mixer.process(mrt2, heart, np.zeros(frames, dtype=np.float32))
    assert abs(float(out[-1, 0])) < 0.01


def test_smoothed_gain_approaches_target() -> None:
    gain = SmoothedGain(0.0, sample_rate=8000, seconds=0.05)
    gain.set(1.0)
    values = gain.process(2000)
    assert values[0] < 0.2
    assert values[-1] > 0.9
    assert np.all(np.diff(values) >= 0)


def test_limiter_preserves_quiet_signal() -> None:
    limiter = Limiter(0.9, sample_rate=8000, release_seconds=0.2)
    x = np.full((100, 2), 0.1, dtype=np.float32)
    out = limiter.process(x)
    assert np.allclose(out, x)
    assert limiter.reductions == 0


def test_extreme_tempo_factor_has_a_dead_zone_over_the_sweet_spot() -> None:
    # Raw 60-90 maps to 69-88.5; the whole interval must be strictly untouched.
    assert extreme_tempo_factor(69.0) == 0.0
    assert extreme_tempo_factor(75.5) == 0.0
    assert extreme_tempo_factor(88.5) == 0.0
    assert extreme_tempo_factor(56.0) == 1.0
    assert extreme_tempo_factor(147.0) == 1.0
    assert extreme_tempo_factor(float("nan")) == 0.0
    assert extreme_tempo_factor(0.0) == 0.0

    low = [extreme_tempo_factor(v) for v in np.linspace(50.0, 69.0, 20)]
    high = [extreme_tempo_factor(v) for v in np.linspace(88.5, 140.0, 60)]
    assert all(0.0 <= v <= 1.0 for v in low + high)
    assert all(a >= b for a, b in zip(low, low[1:]))
    assert all(a <= b for a, b in zip(high, high[1:]))

    assert voice_end_fade(0.0) == 0.0
    assert voice_end_fade(1.0) == 0.2


def test_heartbeat_stabilization_leaves_sweet_spot_bit_identical() -> None:
    def render(tempo: float, enabled: bool) -> np.ndarray:
        synth = HeartbeatSynth(
            8000, ArrangementConfig(extreme_bpm_stabilization=enabled)
        )
        synth.set_bpm(tempo)
        return np.concatenate(
            [synth.render(i, 160) for i in range(0, 8000 * 4, 160)]
        )

    for tempo in (69.0, 88.5):
        assert np.array_equal(render(tempo, False), render(tempo, True))

    def crest(x: np.ndarray) -> float:
        peak = float(np.max(np.abs(x)))
        rms = float(np.sqrt(np.mean(x**2)))
        return 20.0 * math.log10(peak / max(rms, 1e-9))

    baseline = render(147.0, False)
    stabilized = render(147.0, True)
    assert crest(stabilized) > crest(baseline) + 1.0
    assert float(np.sqrt(np.mean(stabilized**2))) < 0.85 * float(
        np.sqrt(np.mean(baseline**2))
    )


def test_short_voice_end_fade_closes_the_tail_only_when_enabled() -> None:
    plain = render_voice("stab", 60, 0.139, 0.8, 8000)
    faded = render_voice("stab", 60, 0.139, 0.8, 8000, fit_release=0.2)
    count = max(2, int(round(0.2 * plain.size)))
    assert np.array_equal(plain[:-count], faded[:-count])
    assert float(np.mean(np.abs(faded[-count:]))) < float(
        np.mean(np.abs(plain[-count:]))
    )
    assert abs(float(faded[-1])) < 1e-6

    # The default path is unchanged, so existing voices are bit-for-bit equal.
    assert np.array_equal(
        plain, render_voice("stab", 60, 0.139, 0.8, 8000, fit_release=0.0)
    )

    layers = RealtimeLayers(arrangement_config=ArrangementConfig(), sample_rate=8000)
    layers.set_bpm(88.5)
    assert layers.stats()["extreme_tempo_factor"] == 0.0
    layers.set_bpm(147.0)
    assert layers.stats()["extreme_tempo_factor"] == 1.0
