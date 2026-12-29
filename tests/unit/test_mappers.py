"""Datas do OData V2 não podem depender do fuso de quem lê."""

import subprocess
import sys
from datetime import date

import pytest

from flowguard.providers.mappers import _date


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/Date(1735689600000)/", date(2025, 1, 1)),  # meia-noite UTC: o caso que o SAP envia
        ("/Date(1735689600000+0000)/", date(2025, 1, 1)),  # DateTimeOffset traz o deslocamento
        ("/Date(-86400000)/", date(1969, 12, 31)),
        ("/Date(lixo)/", None),
        ("2025-01-01", date(2025, 1, 1)),
        ("2025-01-01T00:00:00Z", date(2025, 1, 1)),
        ("ontem", None),
        ("", None),
        (date(2025, 1, 1), date(2025, 1, 1)),
    ],
)
def test_sap_dates(raw, expected):
    assert _date(raw) == expected


def test_the_day_is_the_same_west_of_greenwich():
    """O processo roda com o fuso de São Paulo, onde meia-noite UTC ainda é o dia anterior."""
    code = (
        "import time; hasattr(time, 'tzset') and time.tzset();"
        "from flowguard.providers.mappers import _date; print(_date('/Date(1735689600000)/'))"
    )
    folder = __file__.replace("\\", "/").rsplit("/tests/", 1)[0] + "/src"
    import os

    env = {**os.environ, "TZ": "BRT3", "PYTHONPATH": folder}
    shown = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert shown.stdout.strip() == "2025-01-01"
