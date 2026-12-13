"""Generated-composition conditioning.

The session composition is rendered to a short instrumental loop and that loop
conditions Magenta RealTime 2 in two genuine ways:

1. MusicCoCa embeds 10 s windows of the render and the resulting 12 RVQ style
   tokens are fed to MRT2 as it plays.  The window advances with session time,
   so the harmonic/timbral character drifts through the generated form.
2. A 28 s excerpt is encoded by SpectroStream into RVQ tokens and prefilled
   into the transformer state before generation starts.  This is the same
   mechanism the C++ runtime calls ``prefill_state``.

Nothing from the historical *If I Only Had a Heart* recording or transcription
is read here.  The class keeps its historical name because the desktop app and
the configuration surface still call this role ``reference``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import threading
import time
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from diastole import config as cfg
from diastole.config import ArrangementConfig, ReferenceConfig
from diastole.music.material import LoopMaterial
from diastole.music.pitch import PitchProfile
from diastole.music.styles import StylePreset, style_for_prompt


def _digest(*parts: object) -> str:
    h = hashlib.sha1()
    for part in parts:
        h.update(str(part).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def _resample(samples: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return np.asarray(samples, dtype=np.float32)
    g = math.gcd(int(sr_in), int(sr_out))
    up = int(sr_out) // g
    down = int(sr_in) // g
    # resample_poly works along axis 0 for (samples, channels).
    out = resample_poly(samples, up, down, axis=0)
    return np.ascontiguousarray(out, dtype=np.float32)


def load_audio(path: str | Path, sample_rate: int = cfg.SAMPLE_RATE) -> tuple[np.ndarray, int]:
    """Read an audio file as float32 stereo at ``sample_rate``.

    Kept for auditing historical reference material; the runtime uses
    :meth:`ReferenceMusic.load_audio`, which renders the composition.
    """

    import soundfile as sf

    path = Path(path)
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if data.shape[1] == 1:
        data = np.concatenate([data, data], axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    data = _resample(data, int(sr), int(sample_rate))
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak > 1.0:
        data = data / peak
    return data, int(sample_rate)


class ReferenceMusic:
    """Renderer, style-window cache, prefill cache and pitch profile.

    The conditioning source is always the current session's generated
    composition.  ``set_material`` swaps the source without restarting the
    process; the pipeline calls it once before preparing style tokens.
    """

    def __init__(
        self,
        config: ReferenceConfig | None = None,
        *,
        material: LoopMaterial | None = None,
        arrangement: ArrangementConfig | None = None,
    ) -> None:
        self.config = config or ReferenceConfig()
        # A pad click swaps the conditioning tokens while the generation thread
        # may be reading them; keep the swap and the reads mutually exclusive.
        self._style_lock = threading.RLock()
        self._material: LoopMaterial | None = None
        self._arrangement = arrangement or ArrangementConfig()
        # The conditioning render is fixed when the material is assigned, so a
        # later pad click cannot repoint the audio caches at a different timbre.
        self._render_timbre: StylePreset | None = None
        self._audio: np.ndarray | None = None
        self._audio_sr: int = cfg.SAMPLE_RATE
        self._style_tokens: np.ndarray | None = None
        self._style_starts: np.ndarray | None = None
        self._pitch_profile: PitchProfile | None = None
        self._prefill_tokens: np.ndarray | None = None
        self._prefill_state_path: Path | None = None
        self._render_path: Path | None = None
        self.prefill_cache_hit: bool | None = None
        self.prefill_load_seconds = 0.0
        self.prefill_compute_seconds = 0.0
        self._identity = "composition:pending"
        self._style_digest = ""
        self._prefill_digest = ""
        Path(self.config.cache_dir).mkdir(parents=True, exist_ok=True)
        if material is not None:
            self.set_material(material, arrangement=arrangement)

    # -- material / cache identity ---------------------------------------
    @property
    def material(self) -> LoopMaterial | None:
        return self._material

    @property
    def timbre(self) -> StylePreset | None:
        """The pad whose instruments tint the generated conditioning render."""

        return style_for_prompt(self.config.text_style)

    def set_material(
        self,
        material: LoopMaterial,
        *,
        arrangement: ArrangementConfig | None = None,
    ) -> None:
        """Point conditioning at a new composition and drop derived caches."""

        with self._style_lock:
            self._material = material
            if arrangement is not None:
                self._arrangement = arrangement
            self._render_timbre = self.timbre
            self._identity = self._composition_identity()
            self._style_digest = self._compute_style_digest()
            self._prefill_digest = _digest(
                self._identity,
                self.config.prefill_excerpt_start,
                self.config.prefill_excerpt_seconds,
                self.config.prefill_normalize_peak,
            )
            self._audio = None
            self._audio_sr = cfg.SAMPLE_RATE
            self._style_tokens = None
            self._style_starts = None
            self._pitch_profile = None
            self._prefill_tokens = None
            self._prefill_state_path = None
            self._render_path = None
            self.prefill_cache_hit = None
            self.prefill_load_seconds = 0.0
            self.prefill_compute_seconds = 0.0

    def _composition_identity(self) -> str:
        material = self._material
        if material is None:
            return "composition:pending"
        arrangement = self._arrangement
        timbre = self._render_timbre
        return (
            f"composition:{material.cache_key()}"
            f":render={self.config.render_seconds}"
            f":texture={arrangement.texture}"
            f":perc={int(arrangement.percussion)}"
            f":half={int(arrangement.half_time)}"
            f":bass={int(arrangement.enable_bass)}"
            f":pad={int(arrangement.enable_pad)}"
            f":melody={int(arrangement.enable_melody)}"
            f":harmonic={arrangement.harmonic_rhythm_beats}"
            f":timbre={timbre.key if timbre is not None else 'default'}"
            f":version={cfg.COMPOSITION_RENDER_VERSION}"
        )

    def _compute_style_digest(self) -> str:
        """Cache key for the current style prompt (same inputs as at startup)."""

        return _digest(
            self._identity,
            self.config.style_clip_seconds,
            self.config.style_hop_seconds,
            self.config.style_mode,
            self.config.text_style if self.config.text_style_blend > 0 else "",
            self.config.text_style_blend,
        )

    # -- style controls ---------------------------------------------------
    def set_text_style(self, text: str) -> None:
        """Point the conditioning at a new MusicCoCa prompt (no model work).

        The cached tokens are dropped so the next :meth:`prepare_style_tokens`
        loads (or builds) the cache for the new digest.  Callers that need the
        tokens immediately should use :meth:`activate_style`.
        """

        with self._style_lock:
            self.config = dataclasses.replace(self.config, text_style=str(text))
            if self._material is not None:
                self._identity = self._composition_identity()
            self._style_digest = self._compute_style_digest()
            self._style_tokens = None
            self._style_starts = None

    def activate_style(
        self, text: str, progress: callable | None = None
    ) -> np.ndarray:
        """Atomically swap in the tokens for ``text`` and publish them."""

        with self._style_lock:
            self.config = dataclasses.replace(self.config, text_style=str(text))
            if self._material is not None:
                self._identity = self._composition_identity()
            self._style_digest = self._compute_style_digest()
            self._style_tokens = None
            self._style_starts = None
            return self.prepare_style_tokens(progress=progress)

    # -- audio ------------------------------------------------------------
    @property
    def audio(self) -> np.ndarray:
        if self._audio is None:
            self.load_audio()
        assert self._audio is not None
        return self._audio

    @property
    def sample_rate(self) -> int:
        return self._audio_sr

    @property
    def duration(self) -> float:
        if self._audio is None:
            return float(self.config.render_seconds)
        return len(self.audio) / self.sample_rate

    def load_audio(self) -> np.ndarray:
        """Render (or load from cache) the generated conditioning audio."""

        if self._material is None:
            raise RuntimeError("No composition has been assigned to the reference")
        from diastole.music.midi_render import load_or_render

        audio, path = load_or_render(
            self._material,
            seconds=float(self.config.render_seconds),
            sample_rate=cfg.SAMPLE_RATE,
            config=self._arrangement,
            directory=self.config.render_cache,
            timbre=self._render_timbre,
            progress=None,
        )
        self._audio = audio
        self._audio_sr = cfg.SAMPLE_RATE
        self._render_path = path
        return self._audio

    # -- pitch profile ----------------------------------------------------
    def pitch_profile(self, force: bool = False) -> PitchProfile:
        if self._pitch_profile is None or force:
            material = self._material
            if material is None:
                self._pitch_profile = PitchProfile.fallback()
            else:
                self._pitch_profile = PitchProfile.from_scale(
                    material.scale_pcs,
                    tonic=material.key_tonic,
                    register_low=material.register_low,
                    register_high=material.register_high,
                    source=f"composition:{material.seed}",
                )
        return self._pitch_profile

    # -- style tokens -----------------------------------------------------
    @property
    def style_cache_path(self) -> Path:
        return Path(self.config.cache_dir) / f"composition_style_{self._style_digest}.npz"

    def style_cache_path_for(self, text: str) -> Path:
        """Return the cache path a style prompt maps to, without mutating state."""

        digest = _digest(
            self._identity,
            self.config.style_clip_seconds,
            self.config.style_hop_seconds,
            self.config.style_mode,
            str(text) if self.config.text_style_blend > 0 else "",
            self.config.text_style_blend,
        )
        return Path(self.config.cache_dir) / f"composition_style_{digest}.npz"

    @property
    def style_tokens(self) -> np.ndarray:
        with self._style_lock:
            if self._style_tokens is None:
                self.prepare_style_tokens()
            assert self._style_tokens is not None
            return self._style_tokens

    def prepare_style_tokens(
        self,
        force: bool = False,
        progress: callable | None = None,
        *,
        model: object | None = None,
        audio_embeddings: np.ndarray | None = None,
    ) -> np.ndarray:
        with self._style_lock:
            if self._identity == "composition:pending":
                raise RuntimeError("No composition has been assigned to the reference")
            path = self.style_cache_path
            if path.exists() and not force:
                data = np.load(path)
                self._style_tokens = data["tokens"].astype(np.int32)
                self._style_starts = data["starts"].astype(np.float64)
                return self._style_tokens

            if progress and audio_embeddings is None:
                progress("Embedding generated conditioning audio with MusicCoCa (first run only)...")
            return self._embed_style_tokens(
                progress=progress, model=model, audio_embeddings=audio_embeddings
            )

    def audio_style_embeddings(
        self, model: object, progress: callable | None = None
    ) -> np.ndarray:
        """Embed the generated render once, shared by every style prompt."""

        from magenta_rt import audio as maudio

        wave = maudio.Waveform(self.audio, self.sample_rate)
        if progress:
            progress("Embedding generated conditioning windows...")
        embeddings = np.asarray(
            model.embed(
                wave,
                pool_across_time=False,
                hop_length=float(self.config.style_hop_seconds),
            ),
            dtype=np.float64,
        )
        if embeddings.ndim == 2:
            embeddings = embeddings[np.newaxis, ...]
        return embeddings

    def _embed_style_tokens(
        self,
        progress: callable | None = None,
        *,
        model: object | None = None,
        audio_embeddings: np.ndarray | None = None,
    ) -> np.ndarray:
        from magenta_rt.musiccoca import MusicCoCa

        if model is None:
            if progress:
                progress("Loading MusicCoCa...")
            model = MusicCoCa()
        embeddings = audio_embeddings
        if embeddings is None:
            embeddings = self.audio_style_embeddings(model, progress)
        embeddings = np.asarray(embeddings, dtype=np.float64)

        blend = float(min(1.0, max(0.0, self.config.text_style_blend)))
        if blend > 0 and self.config.text_style:
            if progress:
                progress(f"Embedding style text: {self.config.text_style!r}")
            text = model.embed(
                self.config.text_style,
                use_mapper=True,
                seed=int(self.config.text_style_seed),
            )
            text = np.asarray(text, dtype=np.float64).reshape(1, -1)
            audio_n = embeddings / np.maximum(
                1e-9, np.linalg.norm(embeddings, axis=-1, keepdims=True)
            )
            text_n = text / max(1e-9, float(np.linalg.norm(text)))
            merged = (1.0 - blend) * audio_n + blend * text_n
            embeddings = merged / np.maximum(
                1e-9, np.linalg.norm(merged, axis=-1, keepdims=True)
            )

        # MusicCoCa's tflite tokenizer expects float32 input.
        embeddings = np.ascontiguousarray(embeddings, dtype=np.float32)
        tokens = np.asarray(model.tokenize(embeddings[0]), dtype=np.int32)
        starts = np.arange(tokens.shape[0], dtype=np.float64) * float(
            self.config.style_hop_seconds
        )
        np.savez(
            self.style_cache_path,
            tokens=tokens,
            starts=starts,
            clip_seconds=self.config.style_clip_seconds,
            hop_seconds=self.config.style_hop_seconds,
        )
        self._style_tokens = tokens
        self._style_starts = starts
        return tokens

    def style_index_at(self, session_time: float) -> int:
        tokens = self.style_tokens
        if tokens.shape[0] == 0:
            raise RuntimeError("Composition style token cache is empty")
        hop = max(1e-6, self.config.style_hop_seconds)
        mode = self.config.style_mode
        if mode == "fixed":
            song_time = max(0.0, float(self.config.style_position_seconds))
        else:
            song_time = (
                float(self.config.style_offset_seconds)
                + float(self.config.style_speed) * max(0.0, float(session_time))
            )
            song_time = song_time % max(1e-6, self.duration)
        index = int(song_time // hop)
        return min(tokens.shape[0] - 1, max(0, index))

    def style_tokens_at(self, session_time: float) -> list[int]:
        index = self.style_index_at(session_time)
        return [int(v) for v in self.style_tokens[index]]

    def style_window_at(self, session_time: float) -> dict:
        index = self.style_index_at(session_time)
        starts = self._style_starts
        start = float(starts[index]) if starts is not None else index * self.config.style_hop_seconds
        return {
            "index": index,
            "start_seconds": round(start, 2),
            "end_seconds": round(start + self.config.style_clip_seconds, 2),
            "tokens": self.style_tokens_at(session_time),
        }

    def style_tokens_for_session(self, session_time: float) -> list[int]:
        """Deterministic mask when no style cache has been prepared.

        This deliberately never triggers MusicCoCa work from the generation
        thread; ``prepare_style_tokens`` is called once during startup.
        """

        if self._style_tokens is None:
            return [-1] * cfg.STYLE_TOKEN_COUNT
        try:
            return self.style_tokens_at(session_time)
        except Exception:
            return [-1] * cfg.STYLE_TOKEN_COUNT

    # -- prefill ----------------------------------------------------------
    @property
    def prefill_tokens_cache_path(self) -> Path:
        return Path(self.config.cache_dir) / f"composition_prefill_tokens_{self._prefill_digest}.npy"

    @property
    def prefill_state_cache_path(self) -> Path:
        if self._prefill_state_path is not None:
            return self._prefill_state_path
        return (
            Path(self.config.cache_dir)
            / f"prefill_state_{self._prefill_digest}.safetensors"
        )

    def prefill_tokens(self, force: bool = False, progress: callable | None = None) -> np.ndarray:
        if self._prefill_tokens is not None and not force:
            return self._prefill_tokens
        path = self.prefill_tokens_cache_path
        if path.exists() and not force:
            self._prefill_tokens = np.load(path).astype(np.int32)
            return self._prefill_tokens

        from diastole._magenta import mx, paths

        if progress:
            progress("Encoding the generated excerpt with SpectroStream...")
        encoder_path = paths.spectrostream_dir() / "spectrostream_encoder.mlxfn"
        encoder = mx.import_function(str(encoder_path))

        audio = self.audio
        sr = self.sample_rate
        start = int(max(0, round(self.config.prefill_excerpt_start * sr)))
        length = int(round(self.config.prefill_excerpt_seconds * sr))
        clip = audio[start : start + length]
        if clip.shape[0] < length:
            pad = np.zeros((length - clip.shape[0], clip.shape[1]), dtype=np.float32)
            clip = np.concatenate([clip, pad], axis=0)
        clip = np.asarray(clip, dtype=np.float32)
        peak = float(np.max(np.abs(clip))) if clip.size else 0.0
        if peak > 0:
            clip = clip * (float(self.config.prefill_normalize_peak) / peak)

        t0 = time.time()
        encoded = np.asarray(encoder(mx.array(clip[np.newaxis, ...], dtype=mx.float32)))
        tokens = encoded[0, 0, :, : cfg.STYLE_TOKEN_COUNT].astype(np.int32)
        trim_front = 25
        trim_back = 25
        tokens = tokens[trim_front : tokens.shape[0] - trim_back]
        if progress:
            progress(
                f"SpectroStream: {tokens.shape[0]} frames in {time.time() - t0:.1f}s"
            )
        np.save(path, tokens)
        self._prefill_tokens = tokens
        return tokens

    def prefill_state(
        self,
        engine: object,
        force: bool = False,
        progress: callable | None = None,
    ) -> list:
        """Return (and cache) the transformer state produced by prefill."""

        from diastole._magenta import mx

        model = getattr(engine, "model_size", getattr(engine, "name", "unknown"))
        tokens = self.prefill_tokens(force=force, progress=progress)
        tokens_digest = _digest(int(tokens.shape[0]), int(tokens.sum()), self._prefill_digest)
        path = Path(self.config.cache_dir) / f"prefill_state_{model}_{tokens_digest}.safetensors"

        if path.exists() and not force:
            if progress:
                progress(f"Loading cached prefill state: {path.name}")
            t_load = time.perf_counter()
            data = mx.load(str(path))
            state = [data[f"state_{i}"] for i in range(len(data))]
            mx.eval(state)
            self._prefill_state_path = path
            self.prefill_cache_hit = True
            self.prefill_load_seconds = time.perf_counter() - t_load
            self.prefill_compute_seconds = 0.0
            meta_path = path.with_suffix(".json")
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    self.prefill_compute_seconds = float(
                        meta.get("compute_seconds", 0.0)
                    )
                except Exception:
                    pass
            return state

        if not hasattr(engine, "prefill"):
            raise TypeError("Engine does not implement prefill()")
        if progress:
            progress(f"Prefilling {tokens.shape[0]} frames (one-time, ~30 s)...")
        state = engine.prefill(tokens, progress=progress)
        mx.eval(state)
        mx.save_safetensors(str(path), {f"state_{i}": a for i, a in enumerate(state)})
        self._prefill_state_path = path
        self.prefill_cache_hit = False
        self.prefill_load_seconds = 0.0
        self.prefill_compute_seconds = float(getattr(engine, "prefill_seconds", 0.0))
        material = self._material
        meta = {
            "model": model,
            "frames": int(tokens.shape[0]),
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": "generated composition",
            "seed": int(material.seed) if material is not None else None,
            "key": material.key_name if material is not None else None,
            "excerpt_start_seconds": self.config.prefill_excerpt_start,
            "excerpt_seconds": self.config.prefill_excerpt_seconds,
            "state_arrays": len(state),
            "compute_seconds": round(
                float(getattr(engine, "prefill_seconds", 0.0)), 2
            ),
        }
        path.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return state

    # -- reporting --------------------------------------------------------
    def info(self) -> dict:
        material = self._material
        info = {
            "conditioning": "generated_composition",
            "cache_dir": str(self.config.cache_dir),
            "render_cache": str(self.config.render_cache),
            "render_seconds": self.config.render_seconds,
            "identity": self._identity,
            "style_clip_seconds": self.config.style_clip_seconds,
            "style_hop_seconds": self.config.style_hop_seconds,
            "style_mode": self.config.style_mode,
            "text_style": self.config.text_style,
            "text_style_blend": self.config.text_style_blend,
        }
        if material is not None:
            info.update(
                {
                    "seed": int(material.seed),
                    "key": material.key_name,
                    "style": material.style,
                    "form_bars": int(material.form_bars),
                    "theme_notes": len(material.theme),
                }
            )
        if self._render_path is not None:
            info["rendered_audio"] = str(self._render_path)
        if self._audio is not None:
            info["duration_seconds"] = round(self.duration, 3)
            info["sample_rate"] = self.sample_rate
        if self._style_tokens is not None:
            info["style_windows"] = int(self._style_tokens.shape[0])
        if self._prefill_tokens is not None:
            info["prefill_frames"] = int(self._prefill_tokens.shape[0])
        info["pitch_profile"] = self.pitch_profile().as_dict()
        return info
