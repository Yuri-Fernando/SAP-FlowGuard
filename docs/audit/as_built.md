# O que existe e o que foi executado

Situação do código em 2026-12-29, versão 0.3.0. Testes, cobertura e carga foram medidos na CI, no commit `4054999`; os ensaios, numa máquina local, no commit `13f33ba`.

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
| Carga | DONE | [`load.json`](../evidence/load.json) | Runner da CI, 40 s, limite de requisições elevado para o ensaio |
| CI | DONE | [`ci.yml`](../../.github/workflows/ci.yml) | O resultado de cada execução fica na aba Actions |
| Row-Level Security | DONE | 7 testes em PostgreSQL, [ADR-010](../adr/010-rls-segunda-barreira.md) | Segunda barreira; a primeira continua sendo chave composta e filtro |
| Limite de requisições entre réplicas | DONE | 5 testes em Redis, [ADR-012](../adr/012-limite-compartilhado.md) | Sem Redis, volta a contar por processo |
| Rastreamento distribuído | DONE | [`observability_drill.json`](../evidence/observability_drill.json) | Da API ao SAP simulado, passando pela fila |
| Alertas | DONE | [`observability_drill.json`](../evidence/observability_drill.json) | Três provocados e entregues; os outros cinco só com `promtool`. O destino é um receptor local |
| Limpeza de dados operacionais | DONE | [RB-009](../runbooks/RB-009-retencao.md) | Manual, sem agendamento |
| Relatório de qualidade no portal | PARTIAL | [`quality.json`](../evidence/quality.json) | Relatório próprio, entregue ao portão do QualityFabric por arquivos ([`quality_hub.json`](../evidence/quality_hub.json)); sem servidor |
| Cobertura de ramos críticos | PARTIAL | `quality.json` | `security.py` e `sanitize.py` 100%, `services.py` 98,9%; a meta era 100% nos três |
| Consumidor SQS e Lambda | PARTIAL | 4 testes em PostgreSQL, 3 testes de Terraform | Sem AWS real e sem runtime Lambda na imagem |
| Workflows n8n | NOT_RUN | `scripts/validate_workflows.py` | Só a estrutura do JSON é validada |
| Implantação em nuvem | NOT_RUN | | Nenhum `terraform apply` |
| Verificador de contrato do SAP | PARTIAL | [`sap_contract_mock.json`](../evidence/sap_contract_mock.json) | Executado só contra o simulado |
| SAP Sandbox com chave real | NOT_RUN | [plano](../plans/sap-sandbox-e-real.md) | Exige chave de API |
| Escrita em SAP real (`live`) | NOT_SUPPORTED | [ADR-007](../adr/007-modos-sap.md) | Desligado |

## Como repetir

| O quê | Comando |
|---|---|
| Testes e cobertura | `python scripts/quality_report.py` |
| Carga | `k6 run tests/load/orders.js` |
| Ensaios de falha | `python scripts/failure_drills.py` |
| Trace e alertas | `python scripts/observability_drill.py`, com o perfil `observability` |
| Contrato do SAP | `python scripts/sap_contract_check.py` |
| Planos de consulta | `python scripts/explain.py` |
| Terraform | `terraform -chdir=infrastructure/aws init -backend=false && terraform -chdir=infrastructure/aws test` |
