"""Low-latency PCM fan-out for browser playback.

The existing runtime pipeline already mixes its final audio in
``AudioPlayer._emit`` (deterministic heartbeat/arrangement + limiter) and
records exactly that stream to WAV.  This module adds a read-only broadcast
tap on that same processed stream: blocks are converted to 16-bit little-endian
stereo PCM, kept in a short bounded replay buffer for reconnect recovery, and
delivered to HTTP streaming subscribers.

The server remains the only place that generates audio.  Browser clients
receive PCM over ``GET /api/v1/sessions/{id}/audio`` and schedule it with the
Web Audio API.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from typing import Any

import numpy as np

from diastole.audio.chain_metrics import chain_metrics
from .config import API_PREFIX

DEFAULT_BACKLOG_SECONDS = 12.0
DEFAULT_SUBSCRIBER_QUEUE = 300


class AudioStreamClosed(Exception):
    """Raised when subscribing to a closed/ended session stream."""


class AudioSubscription:
    """One HTTP listener attached to a :class:`PcmHub`."""

    def __init__(
        self,
        hub: "PcmHub",
        loop: asyncio.AbstractEventLoop,
        *,
        max_queue: int = DEFAULT_SUBSCRIBER_QUEUE,
    ) -> None:
        self.hub = hub
        self.loop = loop
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=max_queue)
        self.closed = False
        self.dropped_chunks = 0
        self._end_delivered = False

    def deliver(self, payload: bytes | None) -> None:
        if self.closed or self._end_delivered:
            return
        try:
            self.loop.call_soon_threadsafe(self._deliver, payload)
        except RuntimeError:
            self.closed = True

    def _deliver(self, payload: bytes | None) -> None:
        if self.closed:
            return
        if payload is None:
            self._end_delivered = True
            while self.queue.full():
                try:
                    self.queue.get_nowait()
                    self.dropped_chunks += 1
                except asyncio.QueueEmpty:
                    break
            try:
                self.queue.put_nowait(None)
            except asyncio.QueueFull:  # pragma: no cover - defensive
                pass
            return
        if self.queue.full():
            # A stalled client cannot keep the real-time stream alive.  Drop
            # the oldest queued chunk and let the client's reconnect logic
            # recover the missing frames from the hub backlog.
            try:
                self.queue.get_nowait()
                self.dropped_chunks += 1
            except asyncio.QueueEmpty:  # pragma: no cover - defensive
                pass
        try:
            self.queue.put_nowait(payload)
        except asyncio.QueueFull:  # pragma: no cover - defensive
            self.dropped_chunks += 1

    async def get(self) -> bytes | None:
        return await self.queue.get()


class PcmHub:
    """Processed PCM tap and reconnect buffer for one session."""

    def __init__(
        self,
        *,
        sample_rate: int = 48_000,
        channels: int = 2,
        backlog_seconds: float = DEFAULT_BACKLOG_SECONDS,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.frame_bytes = self.channels * 2
        self.backlog_bytes = max(
            self.frame_bytes, int(backlog_seconds * self.sample_rate) * self.frame_bytes
        )
        self._lock = threading.RLock()
        self._blocks: deque[tuple[int, bytes]] = deque()
        self._backlog_size = 0
        self._total_frames = 0
        self._subscribers: set[AudioSubscription] = set()
        self._closed = False
        self._close_reason: str | None = None

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def total_frames(self) -> int:
        with self._lock:
            return self._total_frames

    @property
    def earliest_frame(self) -> int:
        with self._lock:
            if not self._blocks:
                return self._total_frames
            return self._blocks[0][0]

    def publish(self, samples: Any) -> None:
        """Encode one processed float32 block and fan it out.

        Called by the ``AudioPlayer`` playback thread; never blocks on a slow
        subscriber (per-subscriber queues are bounded and thread-safe).
        """

        array = np.asarray(samples, dtype=np.float32)
        if array.size == 0:
            return
        if array.ndim == 1:
            array = array[:, np.newaxis]
        if array.shape[1] != self.channels:
            if array.shape[1] == 1 and self.channels == 2:
                array = np.repeat(array, 2, axis=1)
            else:
                raise ValueError(
                    f"Expected {self.channels} channels, got {array.shape[1]}"
                )
        clean = np.nan_to_num(array, nan=0.0, posinf=1.0, neginf=-1.0)
        pcm = (
            (np.clip(clean, -1.0, 1.0) * 32767.0)
            .astype("<i2", copy=False)
            .tobytes()
        )
        frames = int(array.shape[0])
        # --- Measurement: publish start ---
        chain_metrics.record_publish_start()
        with self._lock:
            if self._closed:
                return
            start_frame = self._total_frames
            self._total_frames += frames
            self._blocks.append((start_frame, pcm))
            self._backlog_size += len(pcm)
            while self._backlog_size > self.backlog_bytes and len(self._blocks) > 1:
                _, dropped = self._blocks.popleft()
                self._backlog_size -= len(dropped)
            subscribers = list(self._subscribers)
        for subscription in subscribers:
            subscription.deliver(pcm)
        # --- Measurement: publish end ---
        chain_metrics.record_publish_end()

    def subscribe(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        since: int | None = None,
        max_queue: int = DEFAULT_SUBSCRIBER_QUEUE,
    ) -> tuple[AudioSubscription, int]:
        """Attach an async listener and return ``(subscription, start_frame)``.

        ``since=None`` starts live at the next published frame.  ``since=N``
        replays from frame N when it is still inside the bounded backlog;
        older positions are clamped to the earliest available frame.  Frames
        are indices into the final processed 48 kHz stereo stream.
        """

        with self._lock:
            if self._closed:
                raise AudioStreamClosed(self._close_reason or "session ended")
            total = self._total_frames
            if since is None:
                start_frame = total
                backlog: list[bytes] = []
            else:
                requested = max(0, int(since))
                start_frame = min(requested, total)
                earliest = self._blocks[0][0] if self._blocks else total
                if start_frame < earliest:
                    start_frame = earliest
                backlog = []
                for block_start, data in self._blocks:
                    block_frames = len(data) // self.frame_bytes
                    block_end = block_start + block_frames
                    if block_end <= start_frame:
                        continue
                    if block_start >= start_frame:
                        backlog.append(data)
                    else:
                        offset = (start_frame - block_start) * self.frame_bytes
                        backlog.append(data[offset:])
                    if block_end >= total:
                        break
            # Make the replay queue large enough to hand over the entropy of
            # the bounded backlog in one go; live overflow still drops oldest.
            capacity = len(backlog) + max(8, int(max_queue))
            subscription = AudioSubscription(self, loop, max_queue=capacity)
            # Enqueue replay before exposing the subscriber to live publishes.
            # The endpoint calls this on its own loop thread, so direct queue
            # insertion preserves backlog-then-live order.
            for chunk in backlog:
                subscription.queue.put_nowait(chunk)
            self._subscribers.add(subscription)
            return subscription, start_frame

    def unsubscribe(self, subscription: AudioSubscription) -> None:
        with self._lock:
            self._subscribers.discard(subscription)
        subscription.closed = True

    def close(self, reason: str = "session ended") -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_reason = reason
            subscribers = list(self._subscribers)
            self._subscribers.clear()
            self._blocks.clear()
            self._backlog_size = 0
        for subscription in subscribers:
            subscription.deliver(None)

    def stream_info(self, session_id: str) -> dict[str, Any]:
        return {
            "session_id": session_id,
            "url": f"{API_PREFIX}/sessions/{session_id}/audio",
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": "s16le",
            "backlog_seconds": round(self.backlog_bytes / (
                self.sample_rate * self.frame_bytes
            ), 3),
        }
