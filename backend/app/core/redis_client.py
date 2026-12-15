import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator

import redis.asyncio as aioredis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class StateStore:
    """
    Redis-backed session/cache/pubsub store with automatic in-memory fallback
    when Redis is unavailable during local development.
    """

    def __init__(self) -> None:
        self._redis: aioredis.Redis | None = None
        self._redis_connected: bool = False
        self._memory_kv: dict[str, tuple[str, float | None]] = {}
        self._memory_lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    @property
    def redis_connected(self) -> bool:
        return self._redis_connected

    async def connect(self) -> None:
        settings = get_settings()
        try:
            client = aioredis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
            await client.ping()
            self._redis = client
            self._redis_connected = True
            logger.info("Connected to Redis at %s", settings.redis_url)
        except Exception as exc:
            self._redis = None
            self._redis_connected = False
            logger.warning(
                "Redis unavailable (%s). Using local in-memory state fallback for dev.",
                exc,
            )

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
            self._redis_connected = False

    async def set_json(self, key: str, value: dict[str, Any], ttl_seconds: int = 3600) -> None:
        payload = json.dumps(value)
        if self._redis is not None:
            try:
                await self._redis.set(key, payload, ex=ttl_seconds)
                return
            except Exception:
                self._redis_connected = False
        async with self._memory_lock:
            self._memory_kv[key] = (payload, time.monotonic() + ttl_seconds)

    async def get_json(self, key: str) -> dict[str, Any] | None:
        if self._redis is not None:
            try:
                raw = await self._redis.get(key)
                return json.loads(raw) if raw else None
            except Exception:
                self._redis_connected = False
        async with self._memory_lock:
            entry = self._memory_kv.get(key)
            if not entry:
                return None
            payload, expires_at = entry
            if expires_at is not None and time.monotonic() > expires_at:
                self._memory_kv.pop(key, None)
                return None
            return json.loads(payload)

    async def delete(self, key: str) -> None:
        if self._redis is not None:
            try:
                await self._redis.delete(key)
            except Exception:
                self._redis_connected = False
        async with self._memory_lock:
            self._memory_kv.pop(key, None)

    async def acquire_idempotency_key(self, key: str, ttl_seconds: int = 86400) -> bool:
        """Returns True if key was newly acquired (not a duplicate)."""
        namespaced = f"idemp:{key}"
        if self._redis is not None:
            try:
                ok = await self._redis.set(namespaced, "1", ex=ttl_seconds, nx=True)
                return bool(ok)
            except Exception:
                self._redis_connected = False
        async with self._memory_lock:
            now = time.monotonic()
            existing = self._memory_kv.get(namespaced)
            if existing:
                _, expires_at = existing
                if expires_at is None or now <= expires_at:
                    return False
            self._memory_kv[namespaced] = ("1", now + ttl_seconds)
            return True

    async def publish_event(self, event_type: str, data: dict[str, Any]) -> None:
        event = {"type": event_type, "data": data, "ts": time.time()}
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe_events(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        try:
            while True:
                item = await queue.get()
                yield item
        finally:
            self._subscribers.discard(queue)


state_store = StateStore()
