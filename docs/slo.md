# Objetivos de nível de serviço

São metas de projeto. Não houve operação contínua. Latência e erros vêm de um ensaio curto num runner do GitHub Actions ([`load.json`](evidence/load.json)); os tempos de alerta, de uma máquina local.

| Objetivo | Meta | Como medir | Medido no ensaio |
|---|---|---|---|
| Leitura de pedidos rápida | p95 abaixo de 500 ms | `flowguard_http_request_seconds` | 13,0 ms |
| Visão geral rápida | p95 abaixo de 1 s | idem | 24,6 ms |
| Criar e confirmar pedido | p95 abaixo de 1 s | idem | 29,1 ms |
| Requisições sem erro do servidor | 99,5% | `flowguard_http_requests_total` | nenhuma falha em 1.566 requisições |
| Fila morta vazia | 0 jobs em `DEAD` por mais de 1 h | `flowguard_jobs{status="DEAD"}` | não medido ao longo do tempo |
| Worker vivo | ao menos 1 nos últimos 30 s | `flowguard_workers_alive` | não medido ao longo do tempo |

As metas de latência foram escritas no script de carga antes da medição ([`orders.js`](../tests/load/orders.js)). O ensaio durou 40 s, com 36 iterações por segundo e o limite de requisições elevado.

## Alertas

Oito regras em [`alerts.yml`](../observability/alerts.yml), testadas com `promtool` a cada push. Sobem com `docker compose --profile observability up`. Os tempos vêm do [ensaio](evidence/observability_drill.json), em que a falha foi provocada de verdade e o aviso chegou a um receptor local.

| Alerta | Dispara quando | Falha até o aviso | Runbook |
|---|---|---|---|
| `FlowGuardSapCircuitOpen` | Circuito aberto por 30 s | 41,7 s | [RB-001](runbooks/RB-001-sap-indisponivel.md) |
| `FlowGuardNoWorker` | Nenhum worker vivo por 30 s | 65,2 s | [RB-002](runbooks/RB-002-fila-morta.md) |
| `FlowGuardDatabaseDown` | PostgreSQL sem resposta por 30 s | 78,3 s | [RB-004](runbooks/RB-004-banco-indisponivel.md) |
| `FlowGuardApiDown` | API sem resposta por 1 min | só promtool | [RB-006](runbooks/RB-006-falha-de-implantacao.md) |
| `FlowGuardNewDeadLetters` | Job novo na fila morta | só promtool | [RB-002](runbooks/RB-002-fila-morta.md) |
| `FlowGuardOutboxStuck` | Evento sem publicar por mais de 5 min | só promtool | [RB-002](runbooks/RB-002-fila-morta.md) |
| `FlowGuardErrorRate` | Mais de 0,5% de erros por 2 min | só promtool | [RB-006](runbooks/RB-006-falha-de-implantacao.md) |
| `FlowGuardSlowReads` | p95 das leituras acima de 1 s por 5 min | só promtool | [RB-006](runbooks/RB-006-falha-de-implantacao.md) |

O receptor é um processo local. Ligar o Alertmanager a um canal com gente de plantão depende de quem for operar.
