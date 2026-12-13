"""The public CLI exposes only run/dev/rec and the composed-score options."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from diastole.sensors.base import StaticSensor
from diastole_desktop.interface.cli import _build_config, main


def _base_config_kwargs(**overrides):
    kwargs = dict(
        model="mrt2_small",
        scenario="rest",
        duration=1.0,
        out=None,
        mock=True,
        audio=False,
        prefill=False,
        buffer_seconds=0.4,
        seed=7,
        temperature=1.1,
        top_k=50,
        cfg_notes=2.0,
        cfg_musiccoca=3.0,
        cfg_drums=1.0,
    )
    kwargs.update(overrides)
    return kwargs


def test_cli_commands() -> None:
    assert set(main.commands) == {"run", "dev", "rec"}


@pytest.mark.parametrize("command", ["run", "dev", "rec"])
def test_command_help(command: str) -> None:
    result = CliRunner().invoke(main, [command, "--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output


def test_run_help_advertises_composed_options() -> None:
    result = CliRunner().invoke(main, ["run", "--help"])
    assert result.exit_code == 0
    assert "--form-bars" in result.output
    assert "--seed" in result.output
    assert "--no-conditioning" in result.output
    for removed in ("--conditioning", "--harmonic-mode", "--loop-bars"):
        assert removed not in result.output


def test_run_style_option(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_execute(config: object, **kwargs: object) -> dict:
        captured["config"] = config
        return {}

    monkeypatch.setattr("diastole_desktop.interface.cli._execute", fake_execute)
    result = CliRunner().invoke(main, ["run", "--style", "rock", "--mock", "--no-gui"])
    assert result.exit_code == 0
    assert captured["config"].reference.text_style == "rock"  # type: ignore[attr-defined]


def test_run_gui_flag_opens_qt_console(monkeypatch: pytest.MonkeyPatch) -> None:
    from diastole_desktop import ui

    seen: dict[str, object] = {}

    def fake_run_gui(config: object, **kwargs: object) -> int:
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(ui, "run_gui", fake_run_gui)
    result = CliRunner().invoke(main, ["run", "--gui", "--mock"])
    assert result.exit_code == 0
    assert seen["mock"] is True
    assert seen["connection"] == "simulated"
    assert seen["use_reference"] is True


def test_run_without_style_keeps_the_default() -> None:
    from diastole.config import ReferenceConfig

    default = _build_config(**_base_config_kwargs())
    custom = _build_config(**_base_config_kwargs(text_style="acoustic guitar ballad"))
    assert default.reference.text_style == ReferenceConfig().text_style
    assert custom.reference.text_style == "acoustic guitar ballad"


def test_run_seed_is_generated_once_and_shared(tmp_path) -> None:
    from diastole.runtime.pipeline import Pipeline

    config = _build_config(**_base_config_kwargs(seed=None))
    assert isinstance(config.seed, int)
    assert config.seed >= 1
    # The same resolved seed deterministically defines the session score.
    first = Pipeline(
        config, mock=True, use_reference=False, output_dir=tmp_path, session_name="a"
    )
    again = Pipeline(
        config, mock=True, use_reference=False, output_dir=tmp_path, session_name="b"
    )
    assert first.composition.as_dict() == again.composition.as_dict()


def test_run_passes_resolved_seed_to_sensor(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_create(name: str, **kwargs: object) -> StaticSensor:
        seen["name"] = name
        seen["seed"] = kwargs.get("seed")
        return StaticSensor(60)

    def fake_execute(config: object, **kwargs: object) -> dict:
        seen["config"] = config
        return {}

    monkeypatch.setattr("diastole_desktop.interface.cli.create_connection", fake_create)
    monkeypatch.setattr("diastole_desktop.interface.cli._execute", fake_execute)
    result = CliRunner().invoke(main, ["run", "--mock", "--seed", "4242", "--no-gui"])
    assert result.exit_code == 0
    assert seen["seed"] == 4242
    assert seen["config"].seed == 4242  # type: ignore[attr-defined]


def test_run_accepts_composed_mode_and_form_bars() -> None:
    config = _build_config(
        **_base_config_kwargs(mode="composed", form_bars=32)
    )
    assert config.arrangement.mode == "composed"
    assert config.arrangement.form_bars == 32
    assert not hasattr(config, "analysis")


def test_run_conditioning_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_execute(config: object, **kwargs: object) -> dict:
        seen.update(kwargs)
        return {}

    monkeypatch.setattr("diastole_desktop.interface.cli._execute", fake_execute)
    result = CliRunner().invoke(
        main, ["run", "--mock", "--no-conditioning", "--no-gui"]
    )
    assert result.exit_code == 0
    assert seen["use_reference"] is False


def test_rec_uses_a_random_seed_by_default() -> None:
    from diastole.config import DEFAULT_OUTPUT_DIR

    config = _build_config(
        **_base_config_kwargs(out=str(DEFAULT_OUTPUT_DIR / "rec"), seed=None)
    )
    assert isinstance(config.seed, int)
    assert config.duration == 1.0
