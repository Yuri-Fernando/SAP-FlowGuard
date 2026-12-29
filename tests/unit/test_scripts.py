"""Scripts que decidem se uma evidência vale: precisam recusar a errada."""

import asyncio
import hashlib
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from flowguard.providers.http import ODataHttpClient

SCRIPTS = Path(__file__).parents[2] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def measured(tmp_path):
    report = tmp_path / "junit-unit.xml"
    report.write_text("<testsuite/>")
    digest = hashlib.sha256(report.read_bytes()).hexdigest()
    manifest = {"commit": "a" * 40, "uncommitted_changes": False, "files": {report.name: digest}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def test_untouched_evidence_from_this_commit_is_accepted(measured):
    assert load("quality_hub").problems(measured, "a" * 40) == []


def test_evidence_from_another_commit_is_refused(measured):
    assert "commit atual" in load("quality_hub").problems(measured, "b" * 40)[0]


def test_edited_report_is_refused(measured):
    (measured / "junit-unit.xml").write_text('<testsuite tests="999"/>')
    assert load("quality_hub").problems(measured, "a" * 40) == [
        "junit-unit.xml: alterado depois da medição"
    ]


def test_extra_report_is_refused(measured):
    (measured / "junit-outro.xml").write_text("<testsuite/>")
    assert load("quality_hub").problems(measured, "a" * 40) == [
        "junit-outro.xml: diferente do manifesto"
    ]


def test_missing_manifest_is_refused(tmp_path):
    assert "sem manifesto" in load("quality_hub").problems(tmp_path, "a" * 40)[0]


def check(answer):
    async def run():
        client = ODataHttpClient("http://sap.test", transport=httpx.MockTransport(lambda _: answer))
        fields = {"SalesOrder": "todas", "Net": "SD004"}
        return await load("sap_contract_check").check(client, "/x", fields, 5)

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (httpx.Response(200, json={"d": {"results": [{"SalesOrder": "1", "Net": "5"}]}}), "OK"),
        (httpx.Response(200, json={"value": [{"SalesOrder": "1", "Net": "5"}]}), "OK"),
        (httpx.Response(200, json={"value": [{"SalesOrder": "1"}]}), "MISSING_FIELDS"),
        (httpx.Response(200, json={"value": []}), "EMPTY"),
        (httpx.Response(200, text="<html>login</html>"), "UNEXPECTED_FORMAT"),
        (httpx.Response(401), "REFUSED"),
        (httpx.Response(404), "UNREACHABLE"),
    ],
)
def test_contract_check_tells_apart_what_it_saw(answer, status):
    assert check(answer)["status"] == status


def test_contract_report_never_carries_values():
    row = {"SalesOrder": "NUMERO-SECRETO", "Net": ""}
    found = check(httpx.Response(200, json={"value": [row]}))
    assert "NUMERO-SECRETO" not in json.dumps(found)
    assert found["always_empty"] == ["Net"]
