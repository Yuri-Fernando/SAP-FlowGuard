# ADR-007 · Simulado, sandbox e live

**Estado:** aceita em 2026-12.

## Decisão

| Modo | Leitura | Escrita | Situação |
|---|---|---|---|
| `mock` | SAP simulado local | SAP simulado local | Padrão; usado em todos os testes |
| `sandbox` | SAP Accelerator Hub, com chave | Não existe | Cliente testado com respostas simuladas; não chamado com chave real |
| `hybrid` | Sandbox | SAP simulado, identificado como simulado | Idem |
| `live` | Recusa | Recusa | Desligado: a fábrica de provedores não o constrói |

O simulado imita o que importa para a integração: token CSRF, ETag, paginação, 429 com `Retry-After`, 503, resposta perdida e deduplicação por `command_id`.

## Consequências
O simulado prova o comportamento do FlowGuard diante dessas respostas. Não prova que um SAP real responda assim. Ligar `live` exige contrato de comunicação, usuários técnicos separados e uma nova rodada de testes de contrato.
