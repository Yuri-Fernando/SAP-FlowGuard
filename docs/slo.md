# Objetivos de nível de serviço

São metas de projeto. Não houve operação contínua: os números medidos vêm de ensaios curtos numa máquina local.

| Objetivo | Meta | Como medir | Medido no ensaio |
|---|---|---|---|
| Leitura de pedidos rápida | p95 abaixo de 500 ms | `flowguard_http_request_seconds` | 19,3 ms |
| Visão geral rápida | p95 abaixo de 1 s | idem | 33,3 ms |
| Criar e confirmar pedido | p95 abaixo de 1 s | idem | 95,3 ms |
| Requisições sem erro do servidor | 99,5% | `flowguard_http_requests_total` | nenhuma falha em 1.565 requisições |
| Fila morta vazia | 0 jobs em `DEAD` por mais de 1 h | `flowguard_jobs{status="DEAD"}` | não medido ao longo do tempo |
| Worker vivo | ao menos 1 nos últimos 30 s | `flowguard_workers_alive` | não medido ao longo do tempo |

As metas de latência foram escritas no script de carga antes da medição ([`orders.js`](../tests/load/orders.js)). O ensaio durou 40 s, com 36 iterações por segundo e o limite de requisições elevado.

## Alertas sugeridos

| Condição | Runbook |
|---|---|
| `flowguard_sap_circuit_open == 1` por 5 min | [RB-001](runbooks/RB-001-sap-indisponivel.md) |
| `flowguard_jobs{status="DEAD"} > 0` | [RB-002](runbooks/RB-002-fila-morta.md) |
| `flowguard_incidents_open{severity="CRITICAL"} > 0` | [RB-003](runbooks/RB-003-divergencia-financeira.md) |
| `/api/v1/health/ready` diferente de 200 por 1 min | [RB-004](runbooks/RB-004-banco-indisponivel.md) |
| `flowguard_workers_alive == 0` por 1 min | [RB-002](runbooks/RB-002-fila-morta.md) |

As regras não estão instaladas em nenhum Prometheus deste repositório.
