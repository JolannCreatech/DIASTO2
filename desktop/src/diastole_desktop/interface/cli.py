"""DIASTOLE command line interface."""

from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from diastole.config import (
    DEFAULT_OUTPUT_DIR,
    ArrangementConfig,
    AudioConfig,
    EngineConfig,
    MixConfig,
    ReferenceConfig,
    RuntimeConfig,
)
from diastole.connection import (
    CONNECTIONS,
    GarminHeartRateSensor,
    create_connection,
)
from diastole.runtime.pipeline import Pipeline, resolve_seed

from diastole_desktop import __version__
from diastole_desktop.interface.dashboard import LiveDashboard
from diastole.sensors.base import HeartRateSensor
from diastole.sensors.simulated import SCENARIOS

console = Console()


def _build_config(
    *,
    model: str,
    scenario: str,
    duration: float | None,
    out: str | None,
    mock: bool,
    audio: bool,
    prefill: bool,
    buffer_seconds: float,
    seed: int | None,
    temperature: float,
    top_k: int,
    cfg_notes: float,
    cfg_musiccoca: float,
    cfg_drums: float,
    mode: str = "hybrid",
    heartbeat: bool = True,
    heartbeat_pattern: str = "heartbeat",
    heartbeat_lowpass_hz: float = 140.0,
    heartbeat_drive: float = 1.22,
    heartbeat_decay_scale: float = 1.35,
    heartbeat_subdivision: int = 0,
    heartbeat_organic: float = 0.08,
    heartbeat_body: float = 0.32,
    heartbeat_gain: float = 1.05,
    accompaniment_gain: float = 0.44,
    percussion_gain: float = 0.95,
    mrt2_gain: float = 0.26,
    reference_gain: float = 0.0,
    master_gain: float = 0.86,
    ducking: float = 0.35,
    duck_percussion: float = 0.35,
    texture: str = "electronic",
    percussion: bool = True,
    half_time: bool = False,
    mrt2_filter: bool = True,
    mrt2_highpass_hz: float = 250.0,
    mrt2_lowpass_hz: float = 6000.0,
    mrt2_noise_gate: bool = True,
    mrt2_gate_threshold_db: float = -26.0,
    mrt2_gate_ratio: float = 4.0,
    mrt2_gate_release_seconds: float = 0.15,
    style_mode: str = "fixed",
    text_style: str | None = None,
    text_blend: float = 0.80,
    form_bars: int = 64,
) -> RuntimeConfig:
    session_seed = resolve_seed(seed)
    engine = EngineConfig(
        model_size=model,
        temperature=temperature,
        top_k=top_k,
        cfg_musiccoca=cfg_musiccoca,
        cfg_notes=cfg_notes,
        cfg_drums=cfg_drums,
        prefill=prefill,
    )
    audio_cfg = AudioConfig(enabled=audio, buffer_seconds=buffer_seconds)
    default_text = ReferenceConfig().text_style
    arrangement = ArrangementConfig(
        mode=mode,
        heartbeat=heartbeat,
        heartbeat_pattern=heartbeat_pattern,
        heartbeat_lowpass_hz=heartbeat_lowpass_hz,
        heartbeat_drive=heartbeat_drive,
        heartbeat_decay_scale=heartbeat_decay_scale,
        heartbeat_subdivision=heartbeat_subdivision,
        heartbeat_organic=heartbeat_organic,
        heartbeat_body=heartbeat_body,
        texture=texture,
        percussion=percussion,
        half_time=half_time,
        form_bars=form_bars,
    )
    mix = MixConfig(
        heartbeat_gain=heartbeat_gain,
        accompaniment_gain=accompaniment_gain,
        percussion_gain=percussion_gain,
        mrt2_gain=mrt2_gain,
        reference_gain=reference_gain,
        master_gain=master_gain,
        ducking=ducking,
        duck_percussion=duck_percussion,
        mrt2_filter=mrt2_filter,
        mrt2_highpass_hz=mrt2_highpass_hz,
        mrt2_lowpass_hz=mrt2_lowpass_hz,
        mrt2_noise_gate=mrt2_noise_gate,
        mrt2_gate_threshold_db=mrt2_gate_threshold_db,
        mrt2_gate_ratio=mrt2_gate_ratio,
        mrt2_gate_release_seconds=mrt2_gate_release_seconds,
    )
    reference = ReferenceConfig(
        style_mode=style_mode,
        text_style=default_text if text_style is None else text_style,
        text_style_blend=text_blend,
    )
    return RuntimeConfig(
        engine=engine,
        reference=reference,
        arrangement=arrangement,
        mix=mix,
        audio=audio_cfg,
        scenario=scenario,
        duration=duration,
        output_dir=Path(out) if out else DEFAULT_OUTPUT_DIR,
        seed=session_seed,
    )


def _print_summary(report: dict) -> None:
    if not report:
        console.print("[red]No report was produced.[/red]")
        return
    lat = report["latency_ms"]
    bpm = report["bpm"]
    mus = report["musical"]
    audio = report["audio"]
    pre = report["prefill"]
    table = Table(title="DIASTOLE session summary", show_header=True, header_style="bold cyan")
    table.add_column("Item")
    table.add_column("Result", justify="right")
    table.add_row("Session", report["session"]["name"])
    table.add_row("Mode", report["validation"].get("mode", "legacy"))
    if "seed" in report["session"]:
        table.add_row(
            "Composition",
            f"seed {report['session']['seed']} · {report['session'].get('key', '')}",
        )
    table.add_row("Audio length", f"{report['session']['audio_seconds']:.1f} s")
    table.add_row("BPM range", f"{bpm['min']:.1f} – {bpm['max']:.1f}")
    table.add_row("Tempo range", f"{mus['tempo_min']:.1f} – {mus['tempo_max']:.1f}")
    table.add_row("Mean inference", f"{lat['mean']:.1f} ms/frame (budget 40 ms)")
    table.add_row("p95 inference", f"{lat['p95']:.1f} ms")
    table.add_row("Underruns / dropped", f"{report['buffer']['underruns']} / {report['buffer']['dropped_frames']}")
    table.add_row("Generated windows", str(pre["style_windows"]))
    table.add_row("Prefill", "yes" if pre["used"] else "no")
    table.add_row("Playback", report["playback"]["mode"])
    table.add_row("Audible output", str(report["playback"]["audible"]))
    table.add_row("Note / drum rate", f"{mus['onset_rate_hz']:.2f} / {mus['drum_rate_hz']:.2f} per s")
    table.add_row("Peak / RMS", f"{audio.get('peak', 0):.3f} / {audio.get('rms', 0):.3f}")
    table.add_row("Non-silent WAV", str(report["validation"]["non_silent"]))
    console.print(table)
    console.print(f"[grey62]WAV   {report['paths']['wav']}")
    console.print(f"[grey62]MIDI  {report['paths']['midi']}")
    if "composition" in report["paths"]:
        console.print(f"[grey62]Score {report['paths']['composition']}")
    console.print(f"[grey62]Report {report['paths']['report_json']}")


def _command_reader(pipeline: Pipeline, done: threading.Event) -> None:
    console.print("[grey62]Live commands: bpm <n> | scenario <name> | status | stop[/grey62]")
    while not done.is_set():
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            break
        command = line.strip().lower()
        if not command:
            continue
        parts = command.split()
        try:
            if parts[0] == "bpm" and len(parts) == 2:
                pipeline.set_manual_bpm(float(parts[1]))
                console.print(f"[cyan]manual BPM -> {parts[1]}[/cyan]")
            elif parts[0] == "scenario" and len(parts) == 2:
                pipeline.set_scenario(parts[1])
                console.print(f"[cyan]scenario -> {parts[1]}[/cyan]")
            elif parts[0] == "status":
                console.print(json.dumps(pipeline.snapshot(), indent=2))
            elif parts[0] in ("stop", "quit", "exit"):
                pipeline.stop()
                break
            else:
                console.print("[yellow]Usage: bpm <n> | scenario <name> | status | stop[/yellow]")
        except Exception as exc:
            console.print(f"[red]{type(exc).__name__}: {exc}[/red]")


def _execute(
    config: RuntimeConfig,
    *,
    session_name: str | None,
    mock: bool,
    use_reference: bool,
    dashboard: bool,
    interactive: bool,
    initial_bpm: float | None,
    summary: bool = True,
    sensor: HeartRateSensor | None = None,
) -> dict:
    dash = LiveDashboard(console, enabled=dashboard)
    try:
        pipeline = Pipeline(
            config,
            session_name=session_name,
            mock=mock,
            use_reference=use_reference,
            sensor=sensor,
            progress=lambda msg: console.print(f"[grey62]{msg}[/grey62]"),
        )
    except Exception:
        if sensor is not None:
            sensor.stop()
        raise
    if initial_bpm is not None:
        pipeline.set_manual_bpm(initial_bpm)

    reader_done = threading.Event()
    reader: threading.Thread | None = None
    if interactive:
        reader = threading.Thread(
            target=_command_reader, args=(pipeline, reader_done), daemon=True
        )
        reader.start()

    try:
        report = pipeline.run(
            duration=config.duration,
            dashboard=dash if dashboard else None,
            dashboard_interval=0.2,
        )
    finally:
        reader_done.set()
        dash.close()
        pipeline.stop()
    if summary:
        _print_summary(report)
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="diastole")
def main() -> None:
    """DIASTOLE — heart-rate-conditioned music with Magenta RealTime 2."""


@main.command()
@click.option("--model", default="mrt2_small", show_default=True)
@click.option("--scenario", type=click.Choice(SCENARIOS), default="rest", show_default=True)
@click.option(
    "--connection",
    type=click.Choice(CONNECTIONS),
    default="simulated",
    show_default=True,
    help="Heart-rate input: simulated (default) or garmin (BLE chest strap).",
)
@click.option(
    "--garmin-address",
    default=None,
    help="Garmin BLE address (default: GARMIN_HEART_RATE_ADDRESS env var or built-in address).",
)
@click.option("--bpm", "initial_bpm", type=float, default=None, help="Manual BPM override.")
@click.option("--duration", type=float, default=None, help="Stop after N seconds.")
@click.option("--out", type=click.Path(file_okay=False), default=None)
@click.option("--mock", is_flag=True, help="Use the model-free oscillator engine.")
@click.option("--no-audio", is_flag=True, help="Do not open an audio device (still records WAV).")
@click.option("--no-prefill", is_flag=True, help="Skip SpectroStream prefill.")
@click.option(
    "--no-conditioning",
    "--no-reference",
    "no_reference",
    is_flag=True,
    help="Skip generated MusicCoCa/SpectroStream conditioning (masked style).",
)
@click.option("--no-dashboard", is_flag=True, help="Plain text instead of the live dashboard.")
@click.option("--interactive", is_flag=True, help="Read bpm/scenario/stop commands from stdin.")
@click.option(
    "--gui/--no-gui",
    default=None,
    help="Open the fullscreen PyQt5 console (default when run from a terminal).",
)
@click.option("--buffer", "buffer_seconds", type=float, default=1.6, show_default=True)
@click.option(
    "--seed",
    type=int,
    default=None,
    help="Session seed (default: a fresh random seed; same seed reproduces the same piece).",
)
@click.option("--temperature", type=float, default=1.1, show_default=True)
@click.option("--top-k", type=int, default=50, show_default=True)
@click.option("--cfg-notes", type=float, default=2.0, show_default=True)
@click.option("--cfg-musiccoca", type=float, default=3.0, show_default=True)
@click.option("--cfg-drums", type=float, default=1.0, show_default=True)
@click.option(
    "--mode",
    type=click.Choice(["legacy", "composed", "hybrid"]),
    default="hybrid",
    show_default=True,
    help="legacy=probabilistic timeline, composed=generated score, hybrid=score+heartbeat.",
)
@click.option("--no-heartbeat", is_flag=True, help="Disable the deterministic heartbeat layer.")
@click.option(
    "--heartbeat-pattern",
    type=click.Choice(["heartbeat", "pulse", "kick"]),
    default="heartbeat",
    show_default=True,
)
@click.option("--heartbeat-lowpass", type=float, default=140.0, show_default=True, help="Heartbeat bus low-pass cutoff (Hz).")
@click.option("--heartbeat-drive", type=float, default=1.22, show_default=True, help="Soft saturation amount for the heartbeat.")
@click.option("--heartbeat-decay", type=float, default=1.35, show_default=True, help="Heartbeat decay scale.")
@click.option("--heartbeat-subdivision", type=int, default=0, show_default=True, help="Offbeat ticks per beat; 0 disables the metallic tick.")
@click.option("--heartbeat-organic", type=float, default=0.08, show_default=True, help="Deterministic per-beat heartbeat variation (0-0.2).")
@click.option("--heartbeat-body", type=float, default=0.32, show_default=True, help="Second-harmonic body of the thump (0-0.45); adds presence without lowering the low-pass.")
@click.option("--heartbeat-gain", type=float, default=1.05, show_default=True)
@click.option("--accompaniment-gain", type=float, default=0.44, show_default=True)
@click.option("--percussion-gain", type=float, default=0.95, show_default=True)
@click.option("--mrt2-gain", type=float, default=0.26, show_default=True)
@click.option("--reference-gain", type=float, default=0.0, show_default=True)
@click.option("--master-gain", type=float, default=0.86, show_default=True)
@click.option("--ducking", type=float, default=0.35, show_default=True)
@click.option("--duck-percussion", type=float, default=0.35, show_default=True, help="Extra MRT2 ducking from percussion hits.")
@click.option(
    "--texture",
    type=click.Choice(["electronic", "acoustic"]),
    default="electronic",
    show_default=True,
    help="electronic=syncopated electronic groove, acoustic=sparse bass/pad texture.",
)
@click.option("--no-percussion", is_flag=True, help="Remove snare/hat/clap/tom from the electronic texture.")
@click.option("--half-time", is_flag=True, help="Slower perceived groove: backbeat on beat 3, heavier spacing.")
@click.option("--no-mrt2-filter", is_flag=True, help="Disable the MRT2 atmosphere band-pass.")
@click.option("--no-mrt2-noise-gate", is_flag=True, help="Disable the MRT2 noise-floor expander.")
@click.option("--mrt2-gate-threshold-db", type=float, default=-26.0, show_default=True, help="MRT2 noise-gate threshold.")
@click.option("--mrt2-gate-ratio", type=float, default=4.0, show_default=True, help="MRT2 downward-expansion ratio.")
@click.option("--mrt2-gate-release", type=float, default=0.15, show_default=True, help="MRT2 gate release (s).")
@click.option(
    "--style-mode",
    type=click.Choice(["fixed", "drift", "loop"]),
    default="fixed",
    show_default=True,
)
@click.option(
    "--style",
    "--text-style",
    "text_style",
    default=None,
    help="Free-form MusicCoCa style/genre text, e.g. 'rock' (default: the built-in dark-minor prompt).",
)
@click.option("--text-blend", type=float, default=0.80, show_default=True)
@click.option("--form-bars", type=int, default=64, show_default=True, help="Length of one generated form in bars.")
def run(**kwargs: object) -> None:
    """Run a live heart-rate-conditioned session."""

    config = _build_config(
        model=kwargs["model"],
        scenario=kwargs["scenario"],
        duration=kwargs["duration"],
        out=kwargs["out"],
        mock=kwargs["mock"],
        audio=not kwargs["no_audio"],
        prefill=not kwargs["no_prefill"],
        buffer_seconds=kwargs["buffer_seconds"],
        seed=kwargs["seed"],
        temperature=kwargs["temperature"],
        top_k=kwargs["top_k"],
        cfg_notes=kwargs["cfg_notes"],
        cfg_musiccoca=kwargs["cfg_musiccoca"],
        cfg_drums=kwargs["cfg_drums"],
        mode=kwargs["mode"],
        heartbeat=not kwargs["no_heartbeat"],
        heartbeat_pattern=kwargs["heartbeat_pattern"],
        heartbeat_lowpass_hz=kwargs["heartbeat_lowpass"],
        heartbeat_drive=kwargs["heartbeat_drive"],
        heartbeat_decay_scale=kwargs["heartbeat_decay"],
        heartbeat_subdivision=kwargs["heartbeat_subdivision"],
        heartbeat_organic=kwargs["heartbeat_organic"],
        heartbeat_body=kwargs["heartbeat_body"],
        heartbeat_gain=kwargs["heartbeat_gain"],
        accompaniment_gain=kwargs["accompaniment_gain"],
        percussion_gain=kwargs["percussion_gain"],
        mrt2_gain=kwargs["mrt2_gain"],
        reference_gain=kwargs["reference_gain"],
        master_gain=kwargs["master_gain"],
        ducking=kwargs["ducking"],
        duck_percussion=kwargs["duck_percussion"],
        texture=kwargs["texture"],
        percussion=not kwargs["no_percussion"],
        half_time=kwargs["half_time"],
        mrt2_filter=not kwargs["no_mrt2_filter"],
        mrt2_noise_gate=not kwargs["no_mrt2_noise_gate"],
        mrt2_gate_threshold_db=kwargs["mrt2_gate_threshold_db"],
        mrt2_gate_ratio=kwargs["mrt2_gate_ratio"],
        mrt2_gate_release_seconds=kwargs["mrt2_gate_release"],
        style_mode=kwargs["style_mode"],
        text_style=kwargs["text_style"],
        text_blend=kwargs["text_blend"],
        form_bars=kwargs["form_bars"],
    )
    sensor = create_connection(
        kwargs["connection"],
        scenario=kwargs["scenario"],
        seed=int(config.seed),
        address=kwargs["garmin_address"],
    )
    if isinstance(sensor, GarminHeartRateSensor):
        console.print("[cyan]Connecting to Garmin heart-rate sensor...[/cyan]")
        sensor.start()
        if not sensor.wait_until_ready(timeout=10.0):
            sensor.stop()
            raise click.ClickException(
                f"{sensor.error or 'Garmin heart-rate sensor did not connect.'} "
                "Check that the strap is on/nearby and that the BLE address is "
                "correct (--garmin-address or GARMIN_HEART_RATE_ADDRESS)."
            )
        console.print("[green]Garmin heart-rate sensor connected.[/green]")

    use_gui = kwargs["gui"]
    if use_gui is None:
        use_gui = sys.stdout.isatty()
    if use_gui:
        from diastole_desktop.ui import run_gui

        raise SystemExit(
            run_gui(
                config,
                sensor=sensor,
                mock=bool(kwargs["mock"]),
                use_reference=not kwargs["no_reference"],
                connection=str(kwargs["connection"]),
                garmin_address=kwargs["garmin_address"],
                style=kwargs["text_style"],
            )
        )

    _execute(
        config,
        session_name=None,
        mock=bool(kwargs["mock"]),
        use_reference=not kwargs["no_reference"],
        dashboard=not kwargs["no_dashboard"],
        interactive=bool(kwargs["interactive"]),
        initial_bpm=kwargs["initial_bpm"],
        sensor=sensor,
    )


@main.command()
@click.option("--no-smoke", is_flag=True, help="Skip the model-free smoke session.")
def dev(no_smoke: bool) -> None:
    """Run the test suite, then a short mock session (no model, no audio)."""

    try:
        import pytest
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise click.ClickException("install dev extras with: uv sync --extra dev") from exc

    console.print("[cyan]Running tests...[/cyan]")
    result = pytest.main(["-q"])
    if result:
        raise SystemExit(int(result))
    if no_smoke:
        return

    console.print("[cyan]Running mock smoke session...[/cyan]")
    with tempfile.TemporaryDirectory(prefix="diastole-dev-") as tmp:
        config = _build_config(
            model="mrt2_small",
            scenario="rest",
            duration=1.6,
            out=tmp,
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
        _execute(
            config,
            session_name="dev_smoke",
            mock=True,
            use_reference=False,
            dashboard=False,
            interactive=False,
            initial_bpm=None,
            summary=False,
        )
    console.print("[green]dev OK[/green]")


@main.command()
@click.option("--duration", type=float, default=8.0, show_default=True, help="Segment length in seconds.")
@click.option("--bpm", "initial_bpm", type=float, default=None, help="Manual BPM override (default: rest scenario).")
@click.option("--out", type=click.Path(file_okay=False), default=None, help="Output root (default: outputs/rec).")
@click.option("--mock", is_flag=True, help="Use the model-free oscillator engine.")
@click.option("--no-prefill", is_flag=True, help="Skip SpectroStream prefill.")
@click.option("--no-dashboard", is_flag=True, help="Plain text instead of the live dashboard.")
@click.option("--half-time", is_flag=True, help="Slower, heavier half-time groove.")
@click.option(
    "--seed",
    type=int,
    default=None,
    help="Session seed (default: a fresh random seed).",
)
def rec(
    duration: float,
    initial_bpm: float | None,
    out: str | None,
    mock: bool,
    no_prefill: bool,
    no_dashboard: bool,
    half_time: bool,
    seed: int | None,
) -> None:
    """Record a short WAV segment (no audio device, no live interaction)."""

    config = _build_config(
        model="mrt2_small",
        scenario="rest",
        duration=duration,
        out=out or str(DEFAULT_OUTPUT_DIR / "rec"),
        mock=mock,
        audio=False,
        prefill=not no_prefill,
        buffer_seconds=1.6,
        seed=seed,
        temperature=1.1,
        top_k=50,
        cfg_notes=2.0,
        cfg_musiccoca=3.0,
        cfg_drums=1.0,
        half_time=half_time,
    )
    _execute(
        config,
        session_name=time.strftime("rec_%Y%m%d_%H%M%S"),
        mock=mock,
        use_reference=True,
        dashboard=not no_dashboard,
        interactive=False,
        initial_bpm=initial_bpm,
    )
