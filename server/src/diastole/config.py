"""Central configuration and constants for DIASTOLE.

Everything that has a physical meaning (frame rate, BPM limits, buffer sizes)
lives here so the mapping and the report can quote exactly what was used.
"""

from __future__ import annotations

import dataclasses
import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Repository / asset locations
# ---------------------------------------------------------------------------

def _find_repo_root(start: Path) -> Path:
    """Locate the monorepo root from the source package.

    The package now lives under ``server/src/diastole``, so the old fixed
    ``parents[2]`` would point at ``server/``.  Walk up to the checkout instead:
    an editable workspace install and a source checkout both resolve to the
    directory that owns ``.git`` and the top-level assets.
    """

    for parent in start.parents:
        if (parent / ".git").exists():
            return parent
    for parent in start.parents:
        if (parent / "pyproject.toml").exists() and (parent / "assets").is_dir():
            return parent
    return start.parents[2]


DEV_REPO_ROOT = _find_repo_root(Path(__file__).resolve())


def resolve_resource_root() -> Path:
    """Find the root containing assets/, 3D_assets/, outputs/ and .cache/.

    In development this is the repository root.  A packaged macOS application
    keeps those resources *outside* the .app, in the directory next to it (the
    ``dist/`` folder produced by ``scripts/build_app.sh``).  Set
    ``DIASTOLE_RESOURCE_ROOT`` to move that companion folder elsewhere.
    """

    override = os.environ.get("DIASTOLE_RESOURCE_ROOT")
    if override:
        return Path(override).expanduser().resolve()

    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        # .../Diastole.app/Contents/MacOS/Diastole -> .../dist
        if len(executable.parents) >= 4 and executable.parents[2].name.endswith(".app"):
            return executable.parents[3]
        return executable.parent

    return DEV_REPO_ROOT


# Kept as an explicit alias for code that means "the source checkout".
REPO_ROOT = DEV_REPO_ROOT
RESOURCE_ROOT = resolve_resource_root()
DEFAULT_ASSETS = RESOURCE_ROOT / "assets"
DEFAULT_OUTPUT_DIR = RESOURCE_ROOT / "outputs"
DEFAULT_CACHE_DIR = RESOURCE_ROOT / ".cache"
HISTORICAL_AUDIO = (
    RESOURCE_ROOT / "assets" / "music" / "The Wizard Of Oz - If I Only Had A Heart.mp3"
)
HISTORICAL_MIDI = (
    RESOURCE_ROOT / "assets" / "music" / "basic_pitch_transcription.mid"
)
# Historical aliases kept for analysis scripts that predate the composed score.
REFERENCE_AUDIO = HISTORICAL_AUDIO
REFERENCE_MIDI = HISTORICAL_MIDI

# ---------------------------------------------------------------------------
# MRT2 constants (verified from the Magenta RealTime 2 source)
# ---------------------------------------------------------------------------

SAMPLE_RATE = 48_000
FRAME_RATE = 25
SAMPLES_PER_FRAME = 1_920  # 40 ms at 48 kHz
FRAME_SECONDS = SAMPLES_PER_FRAME / SAMPLE_RATE  # 0.04

STYLE_TOKEN_COUNT = 12
NOTE_TOKEN_COUNT = 128
DRUM_TOKEN_COUNT = 1
CONDITIONING_WIDTH = STYLE_TOKEN_COUNT + NOTE_TOKEN_COUNT + DRUM_TOKEN_COUNT

# The exported .mlxfn adds NUM_RESERVED_TOKENS + 1 (dropout) to raw tokens.
TOKEN_OFFSET = 7
MASK_RAW = -1

NUM_MIDI_PITCHES = 128
DEFAULT_PPQ = 480

# Bump when the deterministic render/voice code changes so cached conditioning
# audio, style tokens and prefill state cannot silently describe an older mix.
# v8: session-seeded procedural composition (generated conditioning audio).
COMPOSITION_RENDER_VERSION = 8
# Historical alias kept for callers that still quote the old cache version.
MIDI_RENDER_VERSION = COMPOSITION_RENDER_VERSION


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class EngineConfig:
    """Parameters for the local MRT2 engine."""

    model_size: str = "mrt2_small"
    temperature: float = 1.1
    top_k: int = 50
    cfg_musiccoca: float = 3.0
    cfg_notes: float = 2.0
    cfg_drums: float = 1.0
    warmup_steps: int = 2
    prefill: bool = True
    prefill_excerpt_start: float = 15.0
    prefill_excerpt_seconds: float = 28.0

    @property
    def cfg_scales(self) -> dict[str, float]:
        return {
            "musiccoca": self.cfg_musiccoca,
            "notes": self.cfg_notes,
            "drums": self.cfg_drums,
        }

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class ReferenceConfig:
    """Configuration for the *generated* conditioning source.

    The class keeps its historical name so the desktop app and existing
    configuration files keep working, but it no longer points at a recording or
    a MIDI file.  :class:`~diastole.music.reference.ReferenceMusic` renders the
    session composition to audio, embeds that audio with MusicCoCa, blends the
    selected text style, and encodes an excerpt with SpectroStream for prefill.
    """

    cache_dir: Path = DEFAULT_CACHE_DIR
    # Length of the instrumental render used for style windows and prefill.
    render_seconds: float = 48.0
    render_cache: Path = DEFAULT_CACHE_DIR / "composition"
    style_clip_seconds: float = 10.0
    style_hop_seconds: float = 5.0
    style_speed: float = 1.0  # how fast we walk through the generated render
    style_offset_seconds: float = 0.0
    prefill_excerpt_start: float = 15.0
    prefill_excerpt_seconds: float = 28.0
    prefill_normalize_peak: float = 0.9

    # --- generated-conditioning options --------------------------------
    style_mode: str = "fixed"  # drift | fixed | loop
    style_position_seconds: float = 0.0
    text_style: str = (
        "dark minor-key deep house, hypnotic and introspective, deep analog bass, "
        "sparse minor piano stabs, dark atmospheric pads, restrained percussion, "
        "nocturnal, instrumental, no vocals, no acoustic guitar, no cheerful melody"
    )
    text_style_blend: float = 0.80  # 0 = generated audio only, 1 = text only
    text_style_seed: int = 0

    def as_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["cache_dir"] = str(self.cache_dir)
        d["render_cache"] = str(self.render_cache)
        return d


@dataclasses.dataclass(frozen=True)
class ProcessorConfig:
    """Heart-rate signal conditioning."""

    min_bpm: float = 30.0
    max_bpm: float = 220.0
    max_sample_age: float = 3.0
    median_window: int = 5
    ema_tau: float = 1.8
    max_slew_bpm_per_s: float = 12.0
    variability_window: int = 12
    arousal_low: float = 50.0
    arousal_high: float = 150.0

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class MappingConfig:
    """BPM -> musical parameters. All monotonic, all bounded."""

    tempo_base: float = 30.0
    tempo_gain: float = 0.65
    tempo_min: float = 50.0
    tempo_max: float = 180.0
    density_base: float = 0.20
    density_gain: float = 0.65
    note_activity_base: float = 0.25
    note_activity_gain: float = 0.60
    dynamics_base: float = 0.45
    dynamics_gain: float = 0.50
    intensity_base: float = 0.15
    intensity_gain: float = 0.75
    drum_gate_threshold: float = 0.28
    subdivision_low: int = 2
    subdivision_high: int = 4

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class SchedulerConfig:
    """Rolling 16th-note lookahead scheduler."""

    lookahead_seconds: float = 1.0
    seed: int = 7
    steps_per_beat: int = 4
    steps_per_bar: int = 16

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class ArrangementConfig:
    """BPM-locked arrangement of the session's composed material.

    ``mode`` selects the behaviour:
      * ``legacy``   - the original probabilistic timeline (iteration 1);
      * ``composed`` - the deterministic bass/pad/lead arrangement;
      * ``hybrid``   - the composed material plus the deterministic heartbeat.

    ``form_bars`` is the length of one generated form.  The default 64 bars is
    long enough that a normal session never hears the whole piece twice; if it
    does, the arranger repeats the form with the live tempo.
    """

    mode: str = "hybrid"
    heartbeat: bool = True
    heartbeat_pattern: str = "heartbeat"  # heartbeat | pulse | kick
    # Offbeat ticks were the main metallic edge in iteration 3.  They are off by
    # default now; set to 2 or 4 only when explicitly wanted.
    heartbeat_subdivision: int = 0  # ticks per beat; 0 disables ticks
    accent_every: int = 4  # beats
    heartbeat_volume_accent: float = 0.22
    # Heartbeat sound design (applied in the synth, not in the score).
    heartbeat_lowpass_hz: float = 140.0
    heartbeat_drive: float = 1.22
    heartbeat_decay_scale: float = 1.35
    heartbeat_organic: float = 0.08  # deterministic per-beat timbre/level variation
    # Weight of the second harmonic inside the thump.  A little more body makes
    # the pulse audible as a heartbeat on small speakers without lowering the
    # low-pass cutoff (which would make it deeper but less distinct).
    heartbeat_body: float = 0.32
    # At tempos outside the 60-90 BPM sweet spot the live layers can pile up:
    # heartbeat tails overlap and short voices end before their ADSR release.
    # When enabled, only those extremes get a tighter heartbeat and soft voice
    # endings, with a smooth ramp and a dead zone over the sweet spot.
    extreme_bpm_stabilization: bool = True
    # "acoustic" keeps a piano/string-like material; "electronic" renders a
    # syncopated, percussion-forward electronic groove.
    texture: str = "electronic"
    percussion: bool = True
    half_time: bool = False
    beats_per_bar: int = 4
    form_bars: int = 64
    harmonic_rhythm_beats: int = 2
    enable_bass: bool = True
    enable_pad: bool = True
    enable_melody: bool = True
    pad_density: float = 0.90

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class MixConfig:
    """Per-layer gains, ducking and limiting for the output mixer."""

    heartbeat_gain: float = 1.05
    accompaniment_gain: float = 0.44  # harmony/bass bus, trimmed to leave heartbeat room
    percussion_gain: float = 0.95  # snare/clap/hats/toms bus, kept un-ducked
    mrt2_gain: float = 0.26
    reference_gain: float = 0.0  # disabled by default
    master_gain: float = 0.86
    limiter_threshold: float = 0.94
    limiter_release_seconds: float = 0.25
    ducking: float = 0.35  # 0..1; heartbeat sidechain on MRT2/harmony
    duck_percussion: float = 0.35  # extra MRT2 ducking from percussion transients
    duck_attack_seconds: float = 0.008
    duck_release_seconds: float = 0.22
    smooth_gain_seconds: float = 0.20
    # MRT2 is used as an atmospheric layer in the electronic mix.  Band-limiting
    # removes the acoustic/low-mid range the deterministic layers already own.
    mrt2_filter: bool = True
    mrt2_highpass_hz: float = 250.0
    mrt2_lowpass_hz: float = 6000.0
    # The model output carries a low-level continuous bed between musical
    # events.  Removing MRT2 in the diagnostic captures removed the persistent
    # background noise, so the fix is applied to that bus only: a soft downward
    # expander attenuates the bed when the atmosphere is quiet while leaving the
    # active texture untouched.  The ratio is deliberately gentle (2:1, not a
    # hard gate) so the atmosphere never chatters.
    mrt2_noise_gate: bool = True
    mrt2_gate_threshold_db: float = -26.0
    mrt2_gate_ratio: float = 4.0
    mrt2_gate_release_seconds: float = 0.15
    record_stems: bool = False
    reference_audio: Path | None = None

    def as_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["reference_audio"] = str(self.reference_audio) if self.reference_audio else None
        return d


@dataclasses.dataclass(frozen=True)
class AudioConfig:
    """Playback and recording."""

    enabled: bool = True
    device: int | str | None = None
    sample_rate: int = SAMPLE_RATE
    channels: int = 2
    block_seconds: float = 0.02
    # Device latency is left at the driver default unless explicitly requested.
    latency: float | str | None = None
    # Buffer large enough to absorb variable MRT2 inference times while keeping
    # total session memory bounded.  3.0 s at 48 kHz stereo = ~72 min of audio
    # capacity; the generation thread only writes when the fill fraction falls
    # below the low-watermark, so the buffer never grows unbounded.
    buffer_seconds: float = 3.0
    # Pre-roll duration: seconds of audio filled before playback starts.
    # With proactive generation after startup, a smaller pre-roll is sufficient
    # because the generation thread immediately keeps the buffer filled.
    # 2.0 s gives enough margin for the initial inference without undue delay.
    start_threshold_seconds: float = 2.0
    target_fill_fraction: float = 0.85
    drain_on_stop: bool = True

    @property
    def block_frames(self) -> int:
        return max(1, round(self.block_seconds * self.sample_rate))

    @property
    def buffer_frames(self) -> int:
        return round(self.buffer_seconds * self.sample_rate)

    @property
    def start_threshold_frames(self) -> int:
        return round(self.start_threshold_seconds * self.sample_rate)

    def as_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["enabled"] = self.enabled
        return d


@dataclasses.dataclass(frozen=True)
class RuntimeConfig:
    """Top-level configuration for one session."""

    engine: EngineConfig = dataclasses.field(default_factory=EngineConfig)
    reference: ReferenceConfig = dataclasses.field(default_factory=ReferenceConfig)
    processor: ProcessorConfig = dataclasses.field(default_factory=ProcessorConfig)
    mapping: MappingConfig = dataclasses.field(default_factory=MappingConfig)
    scheduler: SchedulerConfig = dataclasses.field(default_factory=SchedulerConfig)
    arrangement: ArrangementConfig = dataclasses.field(default_factory=ArrangementConfig)
    mix: MixConfig = dataclasses.field(default_factory=MixConfig)
    audio: AudioConfig = dataclasses.field(default_factory=AudioConfig)
    scenario: str = "rest"
    duration: float | None = None
    output_dir: Path = DEFAULT_OUTPUT_DIR
    seed: int | None = None

    def as_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["engine"] = self.engine.as_dict()
        d["reference"] = self.reference.as_dict()
        d["processor"] = self.processor.as_dict()
        d["mapping"] = self.mapping.as_dict()
        d["scheduler"] = self.scheduler.as_dict()
        d["arrangement"] = self.arrangement.as_dict()
        d["mix"] = self.mix.as_dict()
        d["audio"] = self.audio.as_dict()
        d["output_dir"] = str(self.output_dir)
        return d


def ensure_magenta_home() -> Path:
    """Point MAGENTA_HOME at the symlinked assets beside the app/repo.

    ``magenta_rt.paths`` reads the environment variable at import time, so this
    must run before importing magenta_rt.  The generation module does that.
    An explicit MAGENTA_HOME still wins, which lets a packaged app use an
    external Magenta checkout directly.
    """

    current = os.environ.get("MAGENTA_HOME")
    if current:
        return Path(current)
    os.environ["MAGENTA_HOME"] = str(DEFAULT_ASSETS)
    return DEFAULT_ASSETS


def cache_path(name: str) -> Path:
    DEFAULT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return DEFAULT_CACHE_DIR / name
