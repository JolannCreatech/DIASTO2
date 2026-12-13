"""End-to-end pipeline test with the mock engine (no MRT2 load)."""

from __future__ import annotations

import json
import math
import threading
import time

import numpy as np
import soundfile as sf

from diastole.config import (
    ArrangementConfig,
    AudioConfig,
    EngineConfig,
    RuntimeConfig,
)
from diastole.runtime.pipeline import Pipeline
from diastole.sensors.base import StaticSensor


def test_pipeline_mock_session(tmp_path) -> None:
    config = RuntimeConfig(
        arrangement=ArrangementConfig(mode="legacy"),
        audio=AudioConfig(
            enabled=False, buffer_seconds=0.4, start_threshold_seconds=0.2
        ),
        duration=1.2,
        seed=3,
    )
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        sensor=StaticSensor(60),
        session_name="pipeline_test",
        output_dir=tmp_path,
    )
    report = pipeline.run(duration=1.2)

    assert report["session"]["frames"] == 30
    assert report["validation"]["continuous_frames"] is True
    assert report["validation"]["non_silent"] is True
    assert report["validation"]["midi_written"] is True
    assert report["validation"]["audible_output"] is False
    assert report["audio"]["frames"] == 30 * 1920
    assert report["timeline"]["note_events"] > 0
    assert report["latency_ms"]["frame_budget"] == 40.0
    assert report["latency_ms"]["count"] == 30

    assert pipeline.paths.wav.exists()
    assert pipeline.paths.midi.exists()
    assert pipeline.paths.composition.exists()
    assert pipeline.paths.report_json.exists()
    assert pipeline.paths.report_markdown.exists()
    data, sr = sf.read(pipeline.paths.wav, dtype="float32", always_2d=True)
    assert data.shape == (30 * 1920, 2)
    assert sr == 48000
    on_disk = json.loads(pipeline.paths.report_json.read_text())
    assert on_disk["session"]["name"] == "pipeline_test"
    assert on_disk["session"]["seed"] == 3
    assert on_disk["paths"]["composition"] == str(pipeline.paths.composition)
    melody = on_disk["arrangement"]["melody"]
    assert melody["note_count"] > 0
    assert melody["strong_beat_chord_tone_ratio"] >= 0.9


def test_pipeline_hybrid_mock_session(tmp_path) -> None:
    """Hybrid mode renders deterministic layers and records the mix."""

    config = RuntimeConfig(
        arrangement=ArrangementConfig(mode="hybrid"),
        audio=AudioConfig(
            enabled=False, buffer_seconds=0.4, start_threshold_seconds=0.2
        ),
        duration=1.2,
        seed=3,
    )
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        sensor=StaticSensor(60),
        session_name="pipeline_hybrid",
        output_dir=tmp_path,
    )
    report = pipeline.run(duration=1.2)

    assert report["arrangement"]["mode"] == "hybrid"
    assert report["arrangement"]["key"] == pipeline.composition.key_name
    assert report["arrangement"]["seed"] == 3
    assert report["arrangement"]["form_bars"] == 64
    assert report["arrangement"]["key_tonic"] == pipeline.composition.key_tonic
    assert report["arrangement"]["chords"]
    assert report["arrangement"]["phrases"]
    assert report["arrangement"]["arranger"]["onsets"] > 100
    assert report["arrangement"]["render"]["theme_notes"] > 0
    assert report["validation"]["mixed_layers"] is True
    assert report["validation"]["heartbeat_layer"] is True
    assert report["arrangement"]["layers"]["heartbeat_beat_events"] >= 1
    assert report["audio"]["frames"] == 30 * 1920
    assert report["audio"]["peak"] > 0.01
    assert report["audio"]["clipped_samples"] == 0
    data, sr = sf.read(pipeline.paths.wav, dtype="float32", always_2d=True)
    assert data.shape == (30 * 1920, 2)
    assert sr == 48000


def test_pipeline_resolves_one_seed_for_score_and_sensor(tmp_path) -> None:
    config = RuntimeConfig(duration=0.04, seed=None)
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        session_name="seed_resolution",
        output_dir=tmp_path,
    )
    assert pipeline.seed is not None
    assert pipeline.config.seed == pipeline.seed
    assert pipeline.sensor.seed == pipeline.seed
    assert pipeline.composition.seed == pipeline.seed
    assert pipeline.paths.composition.parent == tmp_path / "seed_resolution"


def test_pipeline_same_seed_reproduces_and_different_seed_varies(tmp_path) -> None:
    def build(seed: int) -> Pipeline:
        return Pipeline(
            RuntimeConfig(duration=0.04, seed=seed),
            mock=True,
            use_reference=False,
            session_name=f"seed_{seed}",
            output_dir=tmp_path,
        )

    first = build(21)
    again = build(21)
    other = build(22)
    assert first.composition.as_dict() == again.composition.as_dict()
    assert first.composition.cache_key() != other.composition.cache_key()
    assert [n.pitch for n in first.composition.notes] != [
        n.pitch for n in other.composition.notes
    ]


def test_pipeline_form_bars_controls_composition_length(tmp_path) -> None:
    config = RuntimeConfig(
        duration=0.04,
        seed=9,
        arrangement=ArrangementConfig(form_bars=32),
    )
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        session_name="form_bars",
        output_dir=tmp_path,
    )
    assert pipeline.composition.form_bars == 32
    assert pipeline.composition.form_beats == 128.0


def test_concurrent_stop_writes_report_once(tmp_path) -> None:
    config = RuntimeConfig(
        arrangement=ArrangementConfig(mode="legacy"),
        audio=AudioConfig(
            enabled=False, buffer_seconds=0.4, start_threshold_seconds=0.2
        ),
        duration=5.0,
        seed=5,
    )
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        sensor=StaticSensor(60),
        session_name="concurrent_stop",
        output_dir=tmp_path,
    )
    pipeline.start()
    time.sleep(0.4)
    barrier = threading.Barrier(3)
    errors: list[BaseException] = []

    def shutdown() -> None:
        barrier.wait()
        try:
            pipeline.stop()
        except BaseException as exc:  # pragma: no cover - failure reporting
            errors.append(exc)

    threads = [threading.Thread(target=shutdown) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=5.0)

    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    report = pipeline.load_report()
    assert report["session"]["frames"] > 0
    assert pipeline.paths.report_json.exists()
    assert pipeline.paths.report_markdown.exists()


def test_pipeline_manual_bpm_changes_processing(tmp_path) -> None:
    config = RuntimeConfig(
        arrangement=ArrangementConfig(mode="legacy"),
        audio=AudioConfig(
            enabled=False, buffer_seconds=0.4, start_threshold_seconds=0.2
        ),
        duration=1.0,
        seed=4,
    )
    pipeline = Pipeline(
        config,
        mock=True,
        use_reference=False,
        sensor=StaticSensor(60),
        session_name="manual_test",
        output_dir=tmp_path,
    )
    pipeline.set_manual_bpm(150)
    report = pipeline.run(duration=1.0)
    assert report["bpm"]["max"] > 60
    assert report["musical"]["density_mean"] > 0.8
    assert report["musical"]["drum_fraction"] > 0.02


class _SilentEngine:
    """Model-free engine so this test measures only the deterministic layers."""

    sample_rate = 48_000
    samples_per_frame = 1920
    frame_seconds = 0.04
    model_size = "silent"
    last_step_ms = 0.0
    step_count = 0
    config = EngineConfig(prefill=False)
    _initial_state: list = []
    _state: list = []

    def step(self, *args, **kwargs):
        self.step_count += 1
        return np.zeros((self.samples_per_frame, 2), dtype=np.float32), 0.0

    def info(self) -> dict:
        return {"model_size": "silent"}

    def reset(self) -> None:
        self.step_count = 0


def _render_extreme_case(tmp_path, bpm: int, stabilized: bool):
    config = RuntimeConfig(
        arrangement=ArrangementConfig(
            mode="hybrid", extreme_bpm_stabilization=stabilized
        ),
        audio=AudioConfig(
            enabled=False, buffer_seconds=0.4, start_threshold_seconds=0.2
        ),
        duration=8.0,
        seed=7,
    )
    pipeline = Pipeline(
        config,
        engine=_SilentEngine(),
        use_reference=False,
        sensor=StaticSensor(bpm),
        session_name=f"extreme_{bpm}_{int(stabilized)}",
        output_dir=tmp_path,
    )
    report = pipeline.run(duration=8.0)
    data, _ = sf.read(pipeline.paths.wav, dtype="float32", always_2d=True)
    peak = float(np.max(np.abs(data)))
    rms = float(np.sqrt(np.mean(data**2)))
    layers = report["arrangement"]["layers"]
    return data, {
        "rms": rms,
        "crest": 20.0 * math.log10(peak / max(rms, 1e-9)),
        "limiter": layers["limiter_reductions"],
        "factor": layers["extreme_tempo_factor"],
    }


def test_prewarm_skips_musiccoca_when_every_pad_is_cached(tmp_path) -> None:
    """A repeat launch must not load MusicCoCa just to re-read token files."""

    import dataclasses

    from diastole.music.styles import STYLE_PRESETS

    pipeline = Pipeline(
        RuntimeConfig(duration=0.04, seed=1),
        mock=True,
        use_reference=False,
        session_name="prewarm",
        output_dir=tmp_path,
    )
    pipeline.use_reference = True
    pipeline._style_prepared = True

    class _CachedReference:
        def __init__(self) -> None:
            self.config = dataclasses.replace(
                pipeline.config.reference, text_style="custom pad"
            )
            self.paths = {}
            self.set_calls: list[str] = []
            self.embed_calls = 0
            for index, preset in enumerate(STYLE_PRESETS):
                path = tmp_path / f"pad_{index}.npz"
                path.write_bytes(b"cached")
                self.paths[preset.prompt] = path

        def style_cache_path_for(self, text: str):
            return self.paths[text]

        def set_text_style(self, text: str) -> None:
            self.set_calls.append(text)

        def audio_style_embeddings(self, *args, **kwargs):
            self.embed_calls += 1
            raise AssertionError("MusicCoCa must not be loaded")

        def activate_style(self, *args, **kwargs):
            raise AssertionError("no style swap is expected")

    fake = _CachedReference()
    pipeline.reference = fake
    pipeline._prewarm_style_caches()

    assert fake.embed_calls == 0
    assert fake.set_calls == ["custom pad"]


def test_extreme_bpm_stabilization_preserves_sweet_spot(tmp_path) -> None:
    for bpm in (60, 90):
        baseline, base_stats = _render_extreme_case(tmp_path, bpm, False)
        stabilized, stab_stats = _render_extreme_case(tmp_path, bpm, True)
        assert np.array_equal(baseline, stabilized)
        assert base_stats["factor"] == stab_stats["factor"] == 0.0


def test_extreme_bpm_stabilization_improves_extreme_tempos(tmp_path) -> None:
    for bpm in (40, 180):
        baseline, base_stats = _render_extreme_case(tmp_path, bpm, False)
        stabilized, stab_stats = _render_extreme_case(tmp_path, bpm, True)
        assert base_stats["factor"] == 0.0
        assert stab_stats["factor"] == 1.0
        # Less sustained low-frequency energy and a healthier peak/RMS ratio
        # mean the limiter is no longer being driven by piled-up heartbeat tails.
        assert stab_stats["rms"] < 0.9 * base_stats["rms"]
        assert stab_stats["crest"] > base_stats["crest"] + 1.0
        assert stab_stats["limiter"] <= base_stats["limiter"] + 1
