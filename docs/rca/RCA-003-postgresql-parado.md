# RCA-003 · PostgreSQL parado

| | |
|---|---|
| Origem | Ensaio de falha planejado, dados sintéticos |
| Severidade | Alta: leituras e escritas param |
| Responsável | Manutenção do projeto |
| Estado | Recuperação automática confirmada; uma limitação registrada |

## Linha do tempo medida

| Tempo | Evento |
|---|---|
| 1,1 s | Pedido de controle concluído |
| 5,4 s | Banco parado |
| 17,1 s | `/health/ready` responde 503 e `/orders` responde 500; `/health/live` segue 200 |
| 18,9 s | Banco religado |
| 19,7 s | API pronta, sem reinício |
| 20,9 s | Worker volta sozinho e conclui um pedido novo |

Fonte: [`failure_drills.json`](../evidence/failure_drills.json).

## Impacto
Indisponibilidade total enquanto o banco esteve parado. É proposital: sem banco não há idempotência nem auditoria, então nada pode ser enviado ao SAP. A cadeia de auditoria continuou íntegra.

## O que o ensaio mostrou
- `live` e `ready` separados evitam que um orquestrador reinicie a API por uma falha que não é dela.
- O worker registra o erro e tenta de novo em vez de encerrar.

## Limitação
A resposta das rotas de dados é 500, não 503. O corpo não vaza detalhe interno e traz `request_id`, mas um cliente não distingue banco parado de defeito. Está no roadmap.
