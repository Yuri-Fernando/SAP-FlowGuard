"""Limite de requisições por cliente, em janela fixa de um minuto.

Com ``REDIS_URL``, a contagem é uma só para todas as réplicas. Sem Redis, ou se ele cair, cada
processo conta sozinho: o limite fica mais frouxo, mas a API não para e nunca fica sem limite.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any

TIMEOUT_SECONDS = 0.25  # o limite não pode custar mais que a própria requisição
log = logging.getLogger("flowguard.ratelimit")


class RateLimiter:
    def __init__(
        self, limit: int, redis_url: str | None = None, clock: Callable[[], float] = time.time
    ) -> None:
        self.limit, self.clock = limit, clock
        self.local: dict[str, int] = defaultdict(int)
        self._retry_at = 0.0
        self._redis: Any = None
        if redis_url:
            from redis.asyncio import Redis

            self._redis = Redis.from_url(
                redis_url, socket_timeout=TIMEOUT_SECONDS, socket_connect_timeout=TIMEOUT_SECONDS
            )

    def key(self, client: str) -> str:
        """O endereço não é guardado: só um resumo, que muda a cada minuto e expira."""
        minute = int(self.clock() // 60)
        who = hashlib.sha256(f"{minute}|{client}".encode()).hexdigest()[:24]
        return f"flowguard:rate:{minute}:{who}"

    async def over(self, client: str) -> bool:
        key = self.key(client)
        if self._redis is not None and time.monotonic() >= self._retry_at:
            try:
                async with self._redis.pipeline(transaction=True) as pipe:
                    count, _ = await pipe.incr(key).expire(key, 120).execute()
                return count > self.limit
            except Exception as error:  # rede, tempo esgotado, Redis reiniciando
                # Uma pausa, para não somar a espera da conexão a cada requisição.
                self._retry_at = time.monotonic() + 5
                log.warning("shared rate limit is off for 5 s: %s", type(error).__name__)
        current = key.rsplit(":", 1)[0]
        for old in [k for k in self.local if not k.startswith(current)]:
            del self.local[old]
        self.local[key] += 1
        return self.local[key] > self.limit

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
