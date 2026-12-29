"""Cliente OData com fronteira de origem, limites, retry e circuit breaker."""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from opentelemetry.trace import SpanKind

from flowguard import telemetry
from flowguard.providers.base import (
    SapCircuitOpenError,
    SapPaginationError,
    SapProviderError,
    SapUnavailableError,
)

RETRYABLE = {429, 502, 503, 504}


@dataclass(frozen=True)
class HttpPolicy:
    max_pages: int = 50
    max_items: int = 20_000
    total_budget_seconds: float = 60.0
    attempts: int = 3
    backoff_seconds: float = 0.25
    max_retry_after_seconds: float = 10.0
    failure_threshold: int = 5
    open_seconds: float = 30.0


class CircuitBreaker:
    """Abre com N falhas entre as últimas 2N chamadas. Depois do descanso, passa uma de teste.

    A janela é por quantidade, não por tempo: o sucesso de antes da queda não atrasa a abertura.
    Chamada preparatória (o GET de CSRF antes de cada POST) só conta quando falha. O sucesso dela
    não prova que o SAP aceita escritas, nem fecha o circuito.
    """

    def __init__(self, policy: HttpPolicy, clock: Callable[[], float] = time.monotonic) -> None:
        self.policy, self.clock = policy, clock
        self.calls: deque[bool] = deque(maxlen=2 * policy.failure_threshold)
        self.opened_at: float | None = None
        self.probing = False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        waited = self.clock() - self.opened_at >= self.policy.open_seconds
        return "half-open" if waited else "open"

    def before_call(self) -> None:
        state = self.state
        if state == "open" or (state == "half-open" and self.probing):
            raise SapCircuitOpenError("SAP circuit is open")
        self.probing = state == "half-open"

    def record(self, ok: bool) -> None:
        self.probing = False
        now = self.clock()
        if self.opened_at is not None:  # resultado da chamada de teste
            self.opened_at = None if ok else now
            self.calls.clear()
            return
        self.calls.append(ok)
        if self.calls.count(False) >= self.policy.failure_threshold:
            self.opened_at = now


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host.lower(), url.port or {"http": 80, "https": 443}.get(url.scheme)


class ODataHttpClient:
    def __init__(
        self,
        base_url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: tuple[str, str] | None = None,
        timeout: float = 15,
        policy: HttpPolicy | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        observe: Callable[[str, int | None, float], None] | None = None,
    ) -> None:
        self.base_url = httpx.URL(base_url.rstrip("/"))
        if self.base_url.scheme not in {"http", "https"} or not self.base_url.host:
            raise ValueError("SAP base URL must be an absolute http(s) URL")
        self.policy = policy or HttpPolicy()
        self.breaker = CircuitBreaker(self.policy)
        self.sleep, self.observe = sleep, observe
        # Redirect nunca é seguido: levaria as credenciais para outro destino.
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            auth=auth,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    def resolve_next_link(self, link: str, current: httpx.URL) -> httpx.URL:
        """Resolve o link da próxima página e exige a mesma origem (anti-SSRF)."""
        if not isinstance(link, str) or not link or any(ord(c) < 33 for c in link) or "\\" in link:
            raise SapPaginationError("SAP returned a malformed next link")
        try:
            target = current.join(link)
        except (httpx.InvalidURL, ValueError) as error:
            raise SapPaginationError("SAP returned a malformed next link") from error
        if target.userinfo or _origin(target) != _origin(self.base_url):
            raise SapPaginationError("SAP next link points to another origin and was rejected")
        return target

    async def send(
        self,
        method: str,
        url: str | httpx.URL,
        *,
        safe: bool | None = None,
        preparatory: bool = False,
        **kwargs,
    ) -> httpx.Response:
        """Envia com breaker. Só operações seguras são repetidas (``safe``; padrão: GET)."""
        safe = method.upper() == "GET" if safe is None else safe
        label = _label(method, url)
        deadline = time.monotonic() + self.policy.total_budget_seconds
        attempts = self.policy.attempts if safe else 1
        for attempt in range(1, attempts + 1):
            self.breaker.before_call()
            started, retry_after = time.perf_counter(), None
            try:
                response = await self._request(label, attempt, method, url, **kwargs)
            except httpx.HTTPError as error:
                self._done(label, None, started, ok=False)
                failure: SapProviderError = SapUnavailableError(
                    f"SAP {method} failed: {type(error).__name__}",
                    sent=not isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)),
                )
                failure.__cause__ = error
            except BaseException:
                self.breaker.probing = False  # cancelamento não pode travar o half-open
                raise
            else:
                # 429 é limite de cota, não SAP fora do ar: não conta para abrir o circuito.
                healthy = response.status_code < 500
                decisive = not (healthy and preparatory)
                self._done(label, response.status_code, started, ok=healthy, decisive=decisive)
                if response.status_code not in RETRYABLE:
                    return response
                retry_after = _retry_after(response)
                failure = SapUnavailableError(
                    f"SAP {method} failed with HTTP {response.status_code}",
                    status_code=response.status_code,
                    retry_after=retry_after,
                )
            delay = self.policy.backoff_seconds * 2 ** (attempt - 1) * (1 + random.random())
            if retry_after is not None:
                delay = max(delay, retry_after)
            if (
                attempt == attempts
                or (retry_after or 0) > self.policy.max_retry_after_seconds
                or time.monotonic() + delay > deadline
            ):
                raise failure
            await self.sleep(delay)
        raise AssertionError("unreachable")

    async def _request(
        self, label: str, attempt: int, method: str, url: str | httpx.URL, **kwargs
    ) -> httpx.Response:
        """Uma tentativa, um span. O SAP recebe o ``traceparent`` para cruzar com o log dele."""
        with telemetry.span(f"SAP {label}", SpanKind.CLIENT, attempt=attempt) as span:
            headers = {**(kwargs.pop("headers", None) or {})}
            if trace := telemetry.current():
                headers["traceparent"] = trace
            response = await self.client.request(method, url, headers=headers, **kwargs)
            span.set_attribute("http.response.status_code", response.status_code)
            return response

    def _done(
        self, label: str, status: int | None, started: float, *, ok: bool, decisive: bool = True
    ) -> None:
        if decisive:
            self.breaker.record(ok)
        else:
            self.breaker.probing = False
        if self.observe:
            self.observe(label, status, (time.perf_counter() - started) * 1000)

    async def get_collection(self, path: str, params: dict[str, Any] | None = None) -> list[dict]:
        deadline = time.monotonic() + self.policy.total_budget_seconds
        results: list[dict] = []
        seen: set[str] = set()
        target: str | httpx.URL = path
        for _ in range(self.policy.max_pages):
            response = await self.send("GET", target, params=params)
            if not response.is_success:
                raise SapProviderError(f"SAP GET failed with HTTP {response.status_code}")
            page, link = _parse(response)
            results.extend(page)
            if len(results) > self.policy.max_items:
                raise SapPaginationError(f"SAP collection exceeded {self.policy.max_items} items")
            if not link:
                return results
            seen.add(str(response.request.url))
            target, params = self.resolve_next_link(link, response.request.url), None
            if str(target) in seen:
                raise SapPaginationError("SAP pagination loop detected")
            if time.monotonic() > deadline:
                raise SapPaginationError("SAP pagination exceeded the time budget")
        raise SapPaginationError(f"SAP collection exceeded {self.policy.max_pages} pages")

    async def health(self, path: str = "/health") -> bool:
        try:
            return (await self.client.get(path)).is_success
        except httpx.HTTPError:
            return False

    async def close(self) -> None:
        await self.client.aclose()


def _label(method: str, url: str | httpx.URL) -> str:
    """``GET A_SalesOrder``: último trecho do caminho, sem query nem identificadores."""
    parts = [
        p for p in httpx.URL(url).path.split("/") if p and not re.fullmatch(r"[0-9a-f-]{32,}", p)
    ]
    # A_SalesOrder('123') vira A_SalesOrder: o rótulo vai para métrica e trace.
    return f"{method} {parts[-1].split('(')[0] if parts else '/'}"


def _parse(response: httpx.Response) -> tuple[list[dict], str | None]:
    """Aceita OData V2 (``d.results``/``__next``) e V4 (``value``/``@odata.nextLink``)."""
    try:
        payload = response.json()
        if "d" in payload:
            data = payload["d"]
            if isinstance(data, list):
                page, link = data, None
            else:
                page, link = data.get("results", [data]), data.get("__next")
        else:
            page, link = payload["value"], payload.get("@odata.nextLink")
        if not isinstance(page, list) or not all(isinstance(row, dict) for row in page):
            raise TypeError
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise SapProviderError("SAP returned an invalid OData payload") from error
    return page, link


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
        except (TypeError, ValueError):
            return None
