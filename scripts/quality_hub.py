"""Entrega ao QualityFabric a última execução de qualidade deste repositório.

    python scripts/quality_report.py
    python scripts/quality_hub.py --qualityfabric ../QualityFabric

Os dois projetos só se conhecem por arquivos: JUnit, cobertura em XML e resumo do k6. Antes de
entregar, confere o manifesto: SHA-256 de cada arquivo, e o commit, que tem de ser o atual. Assim um
resultado antigo ou editado não aparece no Quality Hub como se fosse desta versão.

Grava o resultado do portão em docs/evidence/quality_hub.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
QUALITY = ROOT / "artifacts" / "quality"
K6 = ROOT / "artifacts" / "k6-summary.json"
TARGET = ROOT / "docs" / "evidence" / "quality_hub.json"
# Os mesmos limites da CI (cobertura) e do teste de carga (p95 de escrita).
MIN_COVERAGE, MAX_P95_MS = "80", "500"


def problems(folder: Path, commit: str) -> list[str]:
    """Motivos para não entregar. Lista vazia: tudo confere."""
    try:
        manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    except FileNotFoundError:
        return ["sem manifesto: rode scripts/quality_report.py"]
    found = []
    if manifest["commit"] != commit:
        found.append(f"medido em {manifest['commit'][:7]}, e o commit atual é {commit[:7]}")
    if manifest["uncommitted_changes"]:
        found.append("medido com alterações sem commit")
    present = {path.name for path in folder.glob("*.xml")}
    for name in sorted(present ^ set(manifest["files"])):
        found.append(f"{name}: diferente do manifesto")
    for name in sorted(present & set(manifest["files"])):
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != manifest["files"][name]:
            found.append(f"{name}: alterado depois da medição")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualityfabric", type=Path, required=True, help="pasta do repositório")
    parser.add_argument("--environment", default="local", help="onde a medição rodou")
    parser.add_argument("--db", type=Path, default=ROOT / "artifacts" / "quality_hub.db")
    arguments = parser.parse_args()
    head = ["git", "rev-parse", "HEAD"]
    commit = subprocess.run(head, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    refused = problems(QUALITY, commit)
    if refused:
        print("Não entregue:", *refused, sep="\n- ")
        return 2
    command = [
        sys.executable, "-m", "qualityfabric.cli", "ingest", "--project", "sap-flowguard",
        "--build-id", commit, "--environment", arguments.environment,
        "--db", str(arguments.db.resolve()),
        "--coverage", str(QUALITY / "coverage.xml"), "--min-coverage", MIN_COVERAGE,
    ]  # fmt: skip
    for path in sorted(QUALITY.glob("junit-*.xml")):
        command += ["--junit", str(path)]
    # A carga é opcional, mas a de outro commit não serve.
    load = K6.exists() and json.loads(K6.read_text("utf-8")).get("commit") == commit
    if load:
        command += ["--k6", str(K6), "--max-p95-ms", MAX_P95_MS]
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    answer = subprocess.run(
        command, cwd=arguments.qualityfabric, env=environment, capture_output=True, encoding="utf-8"
    )
    if answer.returncode:
        print(answer.stderr)
        return answer.returncode
    version = subprocess.run(head, cwd=arguments.qualityfabric, capture_output=True, text=True)
    result = json.loads(answer.stdout)
    # O caminho completo só diz como é a pasta de quem mediu.
    result["sources"] = [Path(source).name for source in result["sources"]]
    evidence = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": commit,
        "qualityfabric_commit": version.stdout.strip(),
        "load_included": load,
        "result": result,
    }
    body = json.dumps(evidence, indent=2, ensure_ascii=False) + "\n"
    TARGET.write_text(body, encoding="utf-8", newline="\n")
    print(body)
    return 0 if evidence["result"]["gate_status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
