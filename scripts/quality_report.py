"""Roda as suítes, mede cobertura e grava docs/evidence/quality.json, lido pelo portal.

    TEST_DATABASE_URL=postgresql+psycopg://... PORTAL_URL=http://127.0.0.1:8000 \
        python scripts/quality_report.py

Suíte cujo pré-requisito falta aparece como NOT_RUN e o resultado geral deixa de ser PASS.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
WEB = ROOT / "apps" / "dealer-web"
PORTAL = ["npx", "playwright", "test", "portal"]
TARGET = ROOT / "docs" / "evidence" / "quality.json"


@dataclass
class Suite:
    name: str
    command: list[str]
    cwd: Path
    junit: Path
    needs: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    process: subprocess.Popen | None = None
    seconds: float = 0

    def start(self) -> None:
        if self.needs and not os.getenv(self.needs):
            return
        self.junit.unlink(missing_ok=True)
        program = shutil.which(self.command[0]) or self.command[0]
        self.began = time.monotonic()
        self.process = subprocess.Popen(
            [program, *self.command[1:]], cwd=self.cwd, env={**os.environ, **self.env},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip

    def row(self) -> dict:
        shown = " ".join(
            Path(self.command[0]).stem if i == 0 else c
            for i, c in enumerate(self.command)
            if not any(x in c for x in ("junit", "cov", "output"))
        )  # noqa: E501
        row = {
            "name": self.name,
            "status": "NOT_RUN",
            "tests": 0,
            "failures": 0,
            "seconds": 0,
            "command": shown,
        }  # noqa: E501
        if self.process is None:
            return row
        code = self.process.wait()
        if not self.junit.exists():
            return {**row, "status": "FAIL"}
        tree = ET.parse(self.junit).getroot()
        cases = list(tree.iter("testcase"))
        skipped = sum(case.find("skipped") is not None for case in cases)
        bad = sum(
            case.find("failure") is not None or case.find("error") is not None for case in cases
        )
        # Teste pulado não conta como executado. Suíte inteira pulada não rodou.
        ran = len(cases) - skipped
        status = "NOT_RUN" if not ran else "PASS" if code == 0 and not bad else "FAIL"
        seconds = sum(float(case.get("time") or 0) for case in cases)
        return {
            **row,
            "status": status,
            "tests": ran,
            "failures": bad,
            "seconds": round(seconds, 1),
        }


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)

        def pytest(name: str, path: str, slug: str, needs: str | None = None) -> Suite:
            command = [
                sys.executable, "-m", "pytest", path, "-q", "-p", "no:cacheprovider",
                "--cov=src/flowguard", "--cov=apps/api", "--cov-branch", "--cov-report=",
                f"--junitxml={work / slug}.xml",
            ]  # fmt: skip
            env = {"COVERAGE_FILE": str(work / f".coverage.{slug}")}
            return Suite(name, command, ROOT, work / f"{slug}.xml", needs, env)

        db, tests = "TEST_DATABASE_URL", "tests/integration"
        e2e = WEB / "test-results" / "junit.xml"
        vitest = ["npx", "vitest", "run", "--reporter=junit", f"--outputFile={work / 'web.xml'}"]
        suites = [
            pytest("Unidade", "tests/unit", "unit"),
            pytest("Escrita protegida (PostgreSQL)", f"{tests}/test_writeback.py", "write", db),
            pytest("Consumidor SQS (PostgreSQL)", f"{tests}/test_sqs.py", "sqs", db),
            pytest("DealerOps (PostgreSQL)", f"{tests}/test_dealerops.py", "ops", db),
            Suite("Portal, unidade", vitest, WEB, work / "web.xml"),
            Suite("Portal, ponta a ponta", PORTAL, WEB, e2e, "PORTAL_URL"),
        ]  # fmt: skip
        for suite in suites:
            suite.start()
        rows = [suite.row() for suite in suites]
        data = [str(path) for path in work.glob(".coverage.*")]
        env = {**os.environ, "COVERAGE_FILE": str(work / ".coverage")}
        report = work / "coverage.json"
        for arguments in (["combine", *data], ["json", "-q", "-o", str(report)]):
            tool = [sys.executable, "-m", "coverage", *arguments]
            subprocess.run(tool, cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL)
        coverage = json.loads(report.read_text())
        security = ("security.py", "sanitize.py", "services.py")
        files = {
            Path(name.replace("\\", "/")).name: found["summary"]
            for name, found in coverage["files"].items()
        }  # noqa: E501

    states = {row["status"] for row in rows}
    result = {
        "status": "FAIL" if "FAIL" in states else "NOT_RUN" if "NOT_RUN" in states else "PASS",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(
            git("status", "--porcelain", "--", "src", "apps", "tests", "migrations", "mock_sap")
        ),  # noqa: E501
        "coverage": {
            "lines_percent": round(
                100 * coverage["totals"]["covered_lines"] / coverage["totals"]["num_statements"], 1
            ),  # noqa: E501
            "branches_percent": round(
                100 * coverage["totals"]["covered_branches"] / coverage["totals"]["num_branches"], 1
            ),  # noqa: E501
            "scope": "src/flowguard e apps/api, testes Python",
            "security_modules": {
                name: round(files[name]["percent_covered"], 1) for name in security
            },
        },
        "suites": rows,
    }
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    TARGET.write_text(body, encoding="utf-8", newline="\n")
    print(body)
    if result["status"] == "FAIL":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
