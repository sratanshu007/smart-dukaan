import asyncio
import base64
import json
import logging
import time
from typing import Awaitable, Callable

from app.audio.dsp import PlivoAudioSpec

logger = logging.getLogger(__name__)


class OutboundAudioPacer:
    """
    Frame-aligned paced outbound queue for Plivo WebSocket `playAudio` events.
    Handles:
      - Sample-boundary alignment across uneven Gemini audio chunks
      - Paced 40ms telephony frames (prevents buffer burst / jitter)
      - Instant barge-in cancellation (`clear()` + `clearAudio` event)
      - Checkpoint signaling (`playedStream`) so live call transfer waits for
        the transition sentence to finish playing cleanly
    """

    def __init__(
        self,
        spec: PlivoAudioSpec,
        send_text: Callable[[str], Awaitable[None]],
        frame_ms: int = 40,
    ) -> None:
        self.spec = spec
        self._send_text = send_text
        self.frame_ms = frame_ms
        bytes_per_sample = 1 if spec.codec == "mulaw" else 2
        self.frame_bytes = int((spec.sample_rate * bytes_per_sample * frame_ms) / 1000)

        self._queue: asyncio.Queue[bytes | str | None] = asyncio.Queue(maxsize=400)
        self._remainder = bytearray()
        self._stream_id: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._ai_speaking = False
        self._checkpoint_events: dict[str, asyncio.Event] = {}
        self._closed = False

    def set_stream_id(self, stream_id: str) -> None:
        self._stream_id = stream_id

    @property
    def is_speaking(self) -> bool:
        return self._ai_speaking or not self._queue.empty()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="plivo-audio-pacer")

    async def stop(self) -> None:
        self._closed = True
        self._drain_queue()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _drain_queue(self) -> None:
        self._remainder.clear()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._ai_speaking = False

    async def clear_and_interrupt(self) -> None:
        """Immediately stop outbound AI speech on caller barge-in."""
        self._drain_queue()
        for evt in self._checkpoint_events.values():
            evt.set()
        if self._stream_id:
            payload = {"event": "clearAudio", "streamId": self._stream_id}
            try:
                await self._send_text(json.dumps(payload))
            except Exception as exc:
                logger.debug("clearAudio send skipped: %s", exc)

    async def enqueue_audio(self, audio_bytes: bytes) -> None:
        if self._closed or not audio_bytes:
            return
        self._ai_speaking = True
        self._remainder.extend(audio_bytes)
        while len(self._remainder) >= self.frame_bytes:
            frame = bytes(self._remainder[: self.frame_bytes])
            del self._remainder[: self.frame_bytes]
            await self._put_bounded(frame)

    async def flush_remainder(self) -> None:
        """Flush any sub-frame tail bytes when a Gemini model turn finishes."""
        if self._closed:
            return
        if self._remainder:
            frame = bytes(self._remainder)
            self._remainder.clear()
            await self._put_bounded(frame)
        # Sentinel indicating end of current spoken turn
        await self._put_bounded(None)

    async def send_checkpoint_and_wait(self, name: str, timeout: float = 4.0) -> None:
        """Enqueue a named Plivo checkpoint and wait for `playedStream` confirmation."""
        if self._closed or not self._stream_id:
            return
        evt = asyncio.Event()
        self._checkpoint_events[name] = evt
        await self._put_bounded(f"__CP__:{name}")
        try:
            await asyncio.wait_for(evt.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            logger.debug("Checkpoint %s timed out after %.1fs", name, timeout)
        finally:
            self._checkpoint_events.pop(name, None)

    def notify_played_stream(self, name: str) -> None:
        evt = self._checkpoint_events.get(name)
        if evt:
            evt.set()

    async def _put_bounded(self, item: bytes | str | None) -> None:
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await self._queue.put(item)

    async def _run(self) -> None:
        frame_interval = self.frame_ms / 1000.0
        next_send_at = time.monotonic()
        try:
            while not self._closed:
                item = await self._queue.get()
                if item is None:
                    self._ai_speaking = not self._queue.empty()
                    next_send_at = time.monotonic()
                    continue

                if isinstance(item, str) and item.startswith("__CP__:"):
                    cp_name = item.split(":", 1)[1]
                    if self._stream_id:
                        await self._send_text(
                            json.dumps(
                                {
                                    "event": "checkpoint",
                                    "streamId": self._stream_id,
                                    "name": cp_name,
                                }
                            )
                        )
                    continue

                if not self._stream_id:
                    continue

                now = time.monotonic()
                if next_send_at > now:
                    await asyncio.sleep(next_send_at - now)
                else:
                    # Resync pacing clock if stalled
                    if now - next_send_at > 0.25:
                        next_send_at = now

                msg = {
                    "event": "playAudio",
                    "media": {
                        "contentType": self.spec.content_type_header,
                        "sampleRate": self.spec.sample_rate,
                        "payload": base64.b64encode(item).decode("ascii"),
                    },
                }
                await self._send_text(json.dumps(msg))
                self._ai_speaking = True
                next_send_at += frame_interval
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("OutboundAudioPacer loop ended: %s", exc)
