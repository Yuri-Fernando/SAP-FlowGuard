# O que existe e o que foi executado

Situação do código em 2026-12-28, medida no commit `2ac1aa6`.

- **DONE**: implementado, executado e com evidência no repositório.
- **PARTIAL**: parte existe; a coluna de observação diz o que falta.
- **NOT_RUN**: existe no código, mas nunca foi executado no ambiente a que se destina.
- **NOT_SUPPORTED**: não existe ou está desligado de propósito.

| Área | Estado | Evidência | Observação |
|---|---|---|---|
| Correção dos defeitos da v0.1 | DONE | [`baseline_defects.txt`](baseline_defects.txt), `tests/integration/test_writeback.py` | Defeitos reproduzidos antes da correção |
| Escrita protegida (allowlist, aprovação, idempotência, reconciliação) | DONE | 20 testes em PostgreSQL | |
| Identidade, papéis e isolamento por concessionária | DONE | testes de integração | Provedor OIDC externo não foi conectado |
| Cliente OData (origem, limites, retentativa, circuito) | DONE | `tests/unit/test_odata_client.py` | SAP real não foi chamado |
| Pedidos, estoque, entregas e faturas | DONE | 50 testes em PostgreSQL | |
| Outbox, fila, worker, fila morta | DONE | testes e [`failure_drills.json`](../evidence/failure_drills.json) | |
| Detecção DO001 a DO006 | DONE | [`scenarios_ground_truth.json`](../../demo/scenarios_ground_truth.json) | 128 casos plantados, nenhum perdido e nenhum a mais |
| Incidentes com causa raiz obrigatória | DONE | testes de integração | |
| Assistente que só explica | DONE | testes de integração | Sem modelo de linguagem |
| Portal React | DONE | 5 testes de unidade, 9 ponta a ponta | |
| Carga | DONE | [`load.json`](../evidence/load.json) | Máquina local, 40 s, limite de requisições elevado para o ensaio |
| CI | DONE | [`ci.yml`](../../.github/workflows/ci.yml) | O resultado de cada execução fica na aba Actions |
| Rastreamento distribuído | PARTIAL | `apps/api/http.py` | `traceparent` é aceito e devolvido; não há OpenTelemetry nem coletor |
| Relatório de qualidade no portal | PARTIAL | [`quality.json`](../evidence/quality.json) | Relatório próprio; não há integração com ferramenta externa |
| Cobertura de ramos críticos | PARTIAL | `quality.json` | `security.py` 98,0%, `sanitize.py` 95,5%, `services.py` 93,3%; a meta era 100% |
| Consumidor SQS e Lambda | PARTIAL | 4 testes em PostgreSQL, 3 testes de Terraform | Sem AWS real e sem runtime Lambda na imagem |
| Workflows n8n | NOT_RUN | `scripts/validate_workflows.py` | Só a estrutura do JSON é validada |
| Implantação em nuvem | NOT_RUN | | Nenhum `terraform apply` |
| SAP Sandbox com chave real | NOT_RUN | | Exige chave de API |
| Escrita em SAP real (`live`) | NOT_SUPPORTED | [ADR-007](../adr/007-modos-sap.md) | Desligado |
| Row-Level Security | NOT_SUPPORTED | [ADR-004](../adr/004-identidade-e-tenancy.md) | Isolamento por chave composta e filtro na aplicação |

## Como repetir

| O quê | Comando |
|---|---|
| Testes e cobertura | `python scripts/quality_report.py` |
| Carga | `k6 run tests/load/orders.js` |
| Ensaios de falha | `python scripts/failure_drills.py` |
| Planos de consulta | `python scripts/explain.py` |
| Terraform | `terraform -chdir=infrastructure/aws init -backend=false && terraform -chdir=infrastructure/aws test` |
