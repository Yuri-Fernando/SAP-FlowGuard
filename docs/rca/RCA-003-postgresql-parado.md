# RCA-003 · PostgreSQL parado

| | |
|---|---|
| Origem | Ensaio de falha planejado, dados sintéticos |
| Severidade | Alta: leituras e escritas param |
| Responsável | Manutenção do projeto |
| Estado | Recuperação automática confirmada; limitação corrigida na 0.3.0 |

## Linha do tempo medida

| Tempo | Evento |
|---|---|
| 1,1 s | Pedido de controle concluído |
| 5,4 s | Banco parado |
| 17,1 s | `/health/ready` responde 503 e `/orders` responde 500; `/health/live` segue 200 |
| 18,9 s | Banco religado |
| 19,7 s | API pronta, sem reinício |
| 20,9 s | Worker volta sozinho e conclui um pedido novo |

Medido na 0.2.0. O arquivo [`failure_drills.json`](../evidence/failure_drills.json) traz a medição mais recente.

## Impacto
Indisponibilidade total enquanto o banco esteve parado. É proposital: sem banco não há idempotência nem auditoria, então nada pode ser enviado ao SAP. A cadeia de auditoria continuou íntegra.

## O que o ensaio mostrou
- `live` e `ready` separados evitam que um orquestrador reinicie a API por uma falha que não é dela.
- O worker registra o erro e tenta de novo em vez de encerrar.

## Limitação, corrigida na 0.3.0
A resposta das rotas de dados era 500, e um cliente não distinguia banco parado de defeito. Desde a 0.3.0 é 503 com `Retry-After`, e o ensaio só passa com esse código.

Uma parte continua: enquanto o banco está caindo, a requisição pode esperar mais de 10 s antes de responder.
