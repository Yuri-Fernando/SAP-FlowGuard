"""Exporta o contrato OpenAPI versionado: ``python scripts/export_openapi.py``."""

import json
from pathlib import Path

from apps.api.main import create_app
from flowguard.config import Settings

target = Path(__file__).parents[1] / "docs" / "openapi" / "flowguard-v1.json"
target.parent.mkdir(parents=True, exist_ok=True)
schema = create_app(Settings(_env_file=None)).openapi()
target.write_text(json.dumps(schema, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")
print(f"{target.name}: {len(schema['paths'])} rotas")
