"""Provider ligado ao Mock SAP em memória, sem rede e sem esperas."""

import httpx

from flowguard.providers.http import HttpPolicy
from flowguard.providers.mock import MockSapProvider
from mock_sap.main import app as sap_app


async def no_sleep(_: float) -> None:
    return None


def make_provider(timeout: float = 5, **policy) -> MockSapProvider:
    return MockSapProvider(
        "http://sap.test", timeout, transport=httpx.ASGITransport(app=sap_app), sleep=no_sleep,
        policy=HttpPolicy(**{"attempts": 1, "failure_threshold": 1000, **policy}),
    )  # fmt: skip
