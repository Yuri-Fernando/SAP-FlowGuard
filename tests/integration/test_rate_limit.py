"""Limite de requisições compartilhado entre réplicas, com Redis real."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

URL = os.getenv("TEST_REDIS_URL", "")


@pytest.fixture
def redis_url(monkeypatch):
    # Aqui se testa a contagem, não a velocidade da máquina.
    monkeypatch.setattr("flowguard.ratelimit.TIMEOUT_SECONDS", 10)
    if not URL:
        if os.getenv("REQUIRE_POSTGRES"):
            pytest.fail("a CI precisa de TEST_REDIS_URL")
        pytest.skip("defina TEST_REDIS_URL para rodar os testes com Redis")
    return URL


def limiter(limit: int, url: str | None):
    from flowguard.ratelimit import RateLimiter

    return RateLimiter(limit, url, clock=lambda: 1_000_000.0)


def test_two_replicas_share_one_limit(redis_url):
    who = str(uuid4())

    async def scenario():
        replicas = [limiter(5, redis_url), limiter(5, redis_url)]
        answers = [await replicas[n % 2].over(who) for n in range(8)]
        for replica in replicas:
            await replica.close()
        return answers

    assert asyncio.run(scenario()) == [False] * 5 + [True] * 3


def test_the_counter_expires_and_does_not_store_the_address(redis_url):
    import redis

    who = f"10.0.0.{uuid4().hex[:6]}"

    async def scenario():
        found = limiter(5, redis_url)
        await found.over(who)
        await found.close()
        return found.key(who)

    key = asyncio.run(scenario())
    with redis.Redis.from_url(redis_url) as raw:
        assert who not in key and 0 < raw.ttl(key) <= 120


def test_without_redis_each_process_still_limits():
    """Redis fora não pode derrubar a API nem liberar tudo."""

    async def scenario():
        found = limiter(2, "redis://127.0.0.1:1/0")
        answers = [await found.over("a") for _ in range(4)]
        other = await found.over("b")
        await found.close()
        return answers, other

    assert asyncio.run(scenario()) == ([False, False, True, True], False)


def test_memory_mode_forgets_old_minutes():
    from flowguard.ratelimit import RateLimiter

    now = [0.0]
    found = RateLimiter(1, None, clock=lambda: now[0])

    async def scenario():
        first = [await found.over("a") for _ in range(2)]
        now[0] = 61
        return first, await found.over("a"), len(found.local)

    assert asyncio.run(scenario()) == ([False, True], False, 1)


def test_the_api_uses_the_shared_limit(settings, provider, redis_url):
    import redis
    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    with redis.Redis.from_url(redis_url) as raw:
        raw.flushdb()
    changed = settings.model_copy(update={"rate_limit_per_minute": 4, "redis_url": redis_url})
    codes = []
    with (
        TestClient(create_app(changed, provider)) as one,
        TestClient(create_app(changed, provider)) as two,
    ):
        for replica in (one, two):
            replica.app.state.limiter.clock = lambda: 1_000_000.0  # o minuto não vira no meio
        for turn in range(12):
            codes.append((one, two)[turn % 2].get("/api/v1/me").status_code)
    # Sem compartilhar, cada réplica aceitaria 4 e o total seria 8.
    assert codes == [401] * 4 + [429] * 8
