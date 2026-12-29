# RB-009 · Limpeza de dados operacionais

## Quando usar
Uma vez por mês, ou quando as tabelas de jobs, eventos e chamadas ao SAP estiverem crescendo sem necessidade.

## O que sai e o que fica

| Sai, depois do prazo | Fica sempre |
|---|---|
| Jobs concluídos | Jobs em `DEAD`, que esperam decisão |
| Eventos de outbox já publicados | Eventos ainda não publicados |
| Registros de chamada ao SAP com mais de 90 dias | Pedidos, faturas, incidentes e auditoria |
| Comandos concluídos ou falhos já vencidos | Comandos `UNKNOWN` ou em execução |

O prazo mínimo é de 15 dias. O registro do job é o que impede processar o mesmo evento duas vezes, e o SQS pode reentregar uma mensagem por até 14 dias.

## Passos
1. Contar, sem apagar:
   ```bash
   docker compose run --rm seed python -m flowguard.dealerops.retention --days 30
   ```
2. Conferir se os números fazem sentido. Um total muito acima do mês anterior merece investigação antes de apagar.
3. Confirmar que existe backup do dia.
4. Apagar:
   ```bash
   docker compose run --rm seed python -m flowguard.dealerops.retention --days 30 --apply
   ```
5. Contar de novo. O resultado deve ser zero ou perto disso.

A limpeza roda em lotes de mil linhas e pode ser feita com o worker ligado.

## Conferir depois
- `GET /api/v1/audit/verify` continua válido.
- Há um registro `RETENTION_APPLIED` na auditoria, com a contagem.

## Se algo der errado
Interromper no meio é seguro: cada lote é uma transação, e a próxima execução continua de onde parou. Linhas apagadas só voltam do backup.

Não há agendamento automático no repositório. Agendar exige antes decidir o prazo com quem responde pelos dados.
