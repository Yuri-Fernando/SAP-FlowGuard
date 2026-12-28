"""Cliente OData: SSRF, limites, retry e circuit breaker (T-008, T-009, SEC-10)."""

import asyncio
import contextlib

import httpx
import pytest

from flowguard.providers.base import (
    SapCircuitOpenError,
    SapPaginationError,
    SapProviderError,
    SapUnavailableError,
)
from flowguard.providers.http import HttpPolicy, ODataHttpClient


def make(handler, base="https://sap.test/base", **policy):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    found = ODataHttpClient(
        base, headers={"APIKey": "secret"}, transport=httpx.MockTransport(handler), sleep=sleep,
        policy=HttpPolicy(**policy),
    )  # fmt: skip
    found.slept = slept
    return found


def collect(client, path="/Orders", params=None):
    return asyncio.run(client.get_collection(path, params))


def test_follows_v2_and_v4_pages_without_duplicating_the_query():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        page = request.url.params.get("$skiptoken")
        if "v2" in request.url.path:
            nxt = {} if page else {"__next": "https://sap.test/base/v2?$top=1&$skiptoken=2"}
            return httpx.Response(200, json={"d": {"results": [{"n": page}], **nxt}})
        nxt = {} if page else {"@odata.nextLink": "v4?$skiptoken=2"}
        return httpx.Response(200, json={"value": [{"n": page}], **nxt})

    assert collect(make(handler), "/v2", {"$top": 1}) == [{"n": None}, {"n": "2"}]
    assert collect(make(handler), "/v4", {"$top": 1}) == [{"n": None}, {"n": "2"}]
    assert seen[1].count("top=1") == 1


@pytest.mark.parametrize(
    "link",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1/admin",
        "http://sap.test/base/Orders",  # downgrade de https
        "https://sap.test:8443/Orders",
        "https://sap.test@evil.test/Orders",
        "https://user:pass@sap.test/Orders",
        "https://sap.test.evil.test/Orders",
        "//evil.test/Orders",
        "file:///etc/passwd",
        "https://sap.test\\@evil.test/",
        "https://sap.test/a\nb",
        "",
        42,
    ],
)
def test_next_link_to_another_origin_is_never_requested(link):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, json={"value": [], "@odata.nextLink": link})

    if not link:  # link vazio = última página
        assert collect(make(handler)) == []
    else:
        with pytest.raises(SapPaginationError):
            collect(make(handler))
    assert len(requested) == 1


def test_redirect_is_not_followed():
    def handler(request):
        assert request.url.host == "sap.test"
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    with pytest.raises(SapProviderError, match="302"):
        collect(make(handler))


def test_pagination_loop_pages_and_items_are_bounded():
    loop = make(lambda r: httpx.Response(200, json={"value": [], "@odata.nextLink": str(r.url)}))
    with pytest.raises(SapPaginationError, match="loop"):
        collect(loop)

    counter = iter(range(1000))

    def endless(_):
        return httpx.Response(200, json={"value": [{}], "@odata.nextLink": f"?p={next(counter)}"})

    with pytest.raises(SapPaginationError, match="3 pages"):
        collect(make(endless, max_pages=3))
    with pytest.raises(SapPaginationError, match="2 items"):
        collect(make(endless, max_items=2))


@pytest.mark.parametrize(
    "body", [b"not json", b"[]", b'{"x":1}', b'{"value":[1]}', b'{"value":{}}']
)
def test_invalid_payload_is_a_provider_error(body):
    with pytest.raises(SapProviderError, match="invalid OData"):
        collect(make(lambda r: httpx.Response(200, content=body)))


def test_retry_respects_retry_after_and_then_succeeds():
    answers = [httpx.Response(429, headers={"retry-after": "4"}), httpx.Response(503)]
    client = make(lambda r: answers.pop(0) if answers else httpx.Response(200, json={"value": []}))
    assert collect(client) == []
    assert client.slept[0] == 4 and 0 < client.slept[1] < 2


def test_retry_after_beyond_the_limit_gives_up_immediately():
    client = make(lambda r: httpx.Response(429, headers={"retry-after": "3600"}))
    with pytest.raises(SapUnavailableError) as caught:
        collect(client)
    assert client.slept == [] and caught.value.retry_after == 3600


def test_post_is_never_retried():
    calls = []

    def handler(request):
        calls.append(request.method)
        raise httpx.ReadTimeout("lost", request=request)

    with pytest.raises(SapUnavailableError) as caught:
        asyncio.run(make(handler).send("POST", "/write", json={}))
    assert calls == ["POST"] and caught.value.sent is True


def test_connection_refused_is_known_as_not_sent():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SapUnavailableError) as caught:
        asyncio.run(make(handler).send("POST", "/write", json={}))
    assert caught.value.sent is False


def test_circuit_opens_rejects_without_calling_and_recovers():
    calls, healthy, now = [], [False], [0.0]

    def handler(_):
        calls.append(1)
        return httpx.Response(200, json={}) if healthy[0] else httpx.Response(503)

    client = make(handler, attempts=1, failure_threshold=3, open_seconds=30)
    client.breaker.clock = lambda: now[0]

    async def scenario():
        for _ in range(3):
            with pytest.raises(SapUnavailableError):
                await client.send("GET", "/x")
        assert client.breaker.state == "open"
        with pytest.raises(SapCircuitOpenError):
            await client.send("GET", "/x")
        assert len(calls) == 3  # a quarta nem saiu daqui
        now[0] = 31
        with pytest.raises(SapUnavailableError):  # teste falhou: volta a abrir
            await client.send("GET", "/x")
        assert client.breaker.state == "open"
        now[0], healthy[0] = 62, True
        await client.send("GET", "/x")
        assert client.breaker.state == "closed"

    asyncio.run(scenario())


def test_successful_csrf_before_each_failing_post_does_not_hide_the_outage():
    """Regressão: com contagem de falhas seguidas, este circuito nunca abria."""
    client = make(
        lambda r: httpx.Response(200 if r.method == "GET" else 503), attempts=1, failure_threshold=3
    )

    async def scenario():
        for _ in range(3):
            await client.send("GET", "/csrf", preparatory=True)
            with pytest.raises(SapUnavailableError):
                await client.send("POST", "/write")

    asyncio.run(scenario())
    assert client.breaker.state == "open"


def test_healthy_traffic_before_the_outage_does_not_delay_the_circuit():
    """Regressão: com janela de 60 s, o sucesso anterior diluía a falha e pedidos foram à DLQ."""
    healthy = [True]
    client = make(
        lambda r: httpx.Response(200 if healthy[0] or r.method == "GET" else 503),
        attempts=1, failure_threshold=5, open_seconds=0,
    )  # fmt: skip

    async def deliver():
        await client.send("GET", "/csrf", preparatory=True)
        await client.send("POST", "/write")

    async def scenario():
        for _ in range(50):
            await deliver()
        healthy[0] = False
        for _ in range(5):
            assert client.breaker.opened_at is None
            with pytest.raises(SapUnavailableError):
                await deliver()
        assert client.breaker.opened_at is not None
        # Descanso de zero segundo: já é hora do teste. O CSRF passa, mas quem decide é o POST.
        with pytest.raises(SapUnavailableError):
            await deliver()
        assert client.breaker.opened_at is not None
        healthy[0] = True
        await deliver()
        assert client.breaker.state == "closed"

    asyncio.run(scenario())


def test_rare_failures_in_healthy_traffic_do_not_open_it():
    answers = iter([200, 200, 200, 503] * 10)
    client = make(lambda r: httpx.Response(next(answers)), attempts=1, failure_threshold=3)

    async def scenario():
        for _ in range(40):
            with contextlib.suppress(SapUnavailableError):
                await client.send("GET", "/x")

    asyncio.run(scenario())
    assert client.breaker.state == "closed"


def test_rate_limit_does_not_open_the_circuit():
    client = make(lambda r: httpx.Response(429), attempts=1, failure_threshold=2)

    async def scenario():
        for _ in range(5):
            with pytest.raises(SapUnavailableError):
                await client.send("GET", "/x")

    asyncio.run(scenario())
    assert client.breaker.state == "closed"


def test_error_messages_do_not_carry_url_or_credentials():
    client = make(lambda r: httpx.Response(400), base="https://sap.test")
    with pytest.raises(SapProviderError) as caught:
        collect(client, "/Orders", {"apikey": "secret"})
    assert "secret" not in str(caught.value) and "sap.test" not in str(caught.value)
