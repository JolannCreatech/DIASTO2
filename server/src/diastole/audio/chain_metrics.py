"""End-to-end audio chain measurements for diagnostic purposes.

Records timestamps at every step of the audio pipeline so we can observe
exactly where time is spent and where gaps occur.

All timestamps use ``time.monotonic()`` for local duration measurements and
``datetime.now(timezone.utc)`` for cross-component correlation.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any


class _RingDeque:
    """Thread-safe fixed-size deque."""

    def __init__(self, maxlen: int = 200) -> None:
        self._maxlen = maxlen
        self._lock = threading.RLock()
        self._data: deque[Any] = deque(maxlen=maxlen)

    def append(self, item: Any) -> None:
        with self._lock:
            self._data.append(item)

    def copy(self) -> list[Any]:
        with self._lock:
            return list(self._data)


class ChainMetrics:
    """Thread-safe measurements of the complete audio chain.

    Records events at each step:

    * ``generation_start`` / ``generation_end`` — MRT2 inference timing
    * ``ring_write`` — ring buffer write timing
    * ``publish_start`` / ``publish_end`` — PcmHub publish timing
    * ``emit_start`` / ``emit_end`` — AudioPlayer emit timing
    * ``gen_interval`` — time between consecutive generation loop iterations

    Also tracks sequence numbers so we can correlate server-side events with
    client-side reception.
    """

    def __init__(self, maxlen: int = 200) -> None:
        self._lock = threading.RLock()
        self._maxlen = maxlen

        # Per-event ring deques
        self._gen_start_wall: deque[float] = deque(maxlen=maxlen)
        self._gen_end_wall: deque[float] = deque(maxlen=maxlen)
        self._gen_latency_ms: deque[float] = deque(maxlen=maxlen)
        self._gen_timestamp: deque[float] = deque(maxlen=maxlen)  # UTC
        self._gen_sequence: deque[int] = deque(maxlen=maxlen)

        self._ring_write_wall: deque[float] = deque(maxlen=maxlen)
        self._ring_write_duration_us: deque[float] = deque(maxlen=maxlen)

        self._publish_start_wall: deque[float] = deque(maxlen=maxlen)
        self._publish_end_wall: deque[float] = deque(maxlen=maxlen)
        self._publish_delay_ms: deque[float] = deque(maxlen=maxlen)  # gen_end -> publish_end

        self._emit_start_wall: deque[float] = deque(maxlen=maxlen)
        self._emit_end_wall: deque[float] = deque(maxlen=maxlen)
        self._emit_duration_us: deque[float] = deque(maxlen=maxlen)

        self._gen_interval_ms: deque[float] = deque(maxlen=maxlen)
        self._gen_last_wall: float | None = None

        # Counters
        self._gen_count = 0
        self._publish_count = 0
        self._emit_count = 0
        self._dropped_chunks = 0

    # -- generation ---------------------------------------------------------
    def record_gen_start(self, sequence: int) -> None:
        now = time.monotonic()
        with self._lock:
            self._gen_start_wall.append(now)
            self._gen_timestamp.append(time.time())
            self._gen_sequence.append(sequence)
            self._gen_count += 1

    def record_gen_end(self, sequence: int, latency_ms: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._gen_end_wall.append(now)
            self._gen_latency_ms.append(latency_ms)
            if self._gen_last_wall is not None:
                self._gen_interval_ms.append((now - self._gen_last_wall) * 1000.0)
            self._gen_last_wall = now

    # -- ring buffer write --------------------------------------------------
    def record_ring_write(self, duration_us: float) -> None:
        with self._lock:
            self._ring_write_wall.append(time.monotonic())
            self._ring_write_duration_us.append(duration_us)

    # -- publish ------------------------------------------------------------
    def record_publish_start(self) -> None:
        with self._lock:
            self._publish_start_wall.append(time.monotonic())
            self._publish_count += 1

    def record_publish_end(self) -> None:
        with self._lock:
            end_wall = time.monotonic()
            self._publish_end_wall.append(end_wall)
            # Delay from generation end to publish end
            if self._gen_end_wall and self._publish_start_wall:
                n = min(len(self._gen_end_wall), len(self._publish_start_wall))
                if n > 0:
                    delay_ms = (
                        end_wall - self._gen_end_wall[-n]
                    ) * 1000.0
                    self._publish_delay_ms.append(delay_ms)

    # -- emit ---------------------------------------------------------------
    def record_emit_start(self) -> None:
        with self._lock:
            self._emit_start_wall.append(time.monotonic())

    def record_emit_end(self, duration_us: float) -> None:
        with self._lock:
            self._emit_end_wall.append(time.monotonic())
            self._emit_duration_us.append(duration_us)
            self._emit_count += 1

    # -- misc ---------------------------------------------------------------
    def record_dropped_chunk(self) -> None:
        with self._lock:
            self._dropped_chunks += 1

    # -- snapshots ----------------------------------------------------------
    def _mean(self, d: deque[float]) -> float:
        if not d:
            return 0.0
        return sum(d) / len(d)

    def _p95(self, d: deque[float]) -> float:
        if not d:
            return 0.0
        s = sorted(d)
        idx = int(len(s) * 0.95)
        if idx >= len(s):
            idx = len(s) - 1
        return s[idx]

    def _max(self, d: deque[float]) -> float:
        if not d:
            return 0.0
        return max(d)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            gen_lat = list(self._gen_latency_ms)
            gen_int = list(self._gen_interval_ms)
            pub_delay = list(self._publish_delay_ms)
            ring_w = list(self._ring_write_duration_us)
            emit_d = list(self._emit_duration_us)

            return {
                "generation": {
                    "count": self._gen_count,
                    "latency_mean_ms": round(self._mean(gen_lat), 2),
                    "latency_p95_ms": round(self._p95(gen_lat), 2),
                    "latency_max_ms": round(self._max(gen_lat), 2),
                    "interval_mean_ms": round(self._mean(gen_int), 2),
                    "interval_p95_ms": round(self._p95(gen_int), 2),
                    "interval_max_ms": round(self._max(gen_int), 2),
                    # Real-time factor: gen latency / frame duration (40ms)
                    "realtime_factor": round(
                        self._mean(gen_lat) / 40.0, 4
                    ),
                },
                "ring_write": {
                    "duration_mean_us": round(self._mean(ring_w), 2),
                    "duration_max_us": round(self._max(ring_w), 2),
                },
                "publish": {
                    "count": self._publish_count,
                    "delay_mean_ms": round(self._mean(pub_delay), 2),
                    "delay_p95_ms": round(self._p95(pub_delay), 2),
                    "delay_max_ms": round(self._max(pub_delay), 2),
                },
                "emit": {
                    "count": self._emit_count,
                    "duration_mean_us": round(self._mean(emit_d), 2),
                    "duration_max_us": round(self._max(emit_d), 2),
                },
                "dropped_chunks": self._dropped_chunks,
                "buffer_ratio": round(
                    self._mean(gen_lat) / 40.0, 4
                ),
            }

    def reset(self) -> None:
        with self._lock:
            self._gen_start_wall.clear()
            self._gen_end_wall.clear()
            self._gen_latency_ms.clear()
            self._gen_timestamp.clear()
            self._gen_sequence.clear()
            self._ring_write_wall.clear()
            self._ring_write_duration_us.clear()
            self._publish_start_wall.clear()
            self._publish_end_wall.clear()
            self._publish_delay_ms.clear()
            self._emit_start_wall.clear()
            self._emit_end_wall.clear()
            self._emit_duration_us.clear()
            self._gen_interval_ms.clear()
            self._gen_last_wall = None
            self._gen_count = 0
            self._publish_count = 0
            self._emit_count = 0
            self._dropped_chunks = 0


# Global singleton instance
chain_metrics = ChainMetrics()