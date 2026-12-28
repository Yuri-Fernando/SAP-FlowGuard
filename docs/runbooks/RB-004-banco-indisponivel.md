# RB-004 · PostgreSQL indisponível

**Sinais.** `/api/v1/health/ready` responde 503; a API devolve 500 com `request_id`; o worker registra erro de conexão.

**Impacto.** Leituras e escritas param. É proposital: sem banco não há idempotência, auditoria nem aprovação, então nada é enviado ao SAP.

## Diagnóstico
1. `docker compose ps postgres` e `docker compose logs --tail 50 postgres`.
2. Separe: contêiner parado, disco cheio, limite de conexões ou senha.
3. Se a API não sobe e o log diz `Database schema is at X, expected Y`, o banco está bem e falta migrar: `docker compose run --rm migrate`.

## Mitigação
- Restabeleça o banco. Não aponte a aplicação para um banco vazio para "voltar logo": as chaves de idempotência se perdem e comandos repetidos seriam aceitos.
- A API se reconecta sozinha.

## Verificação
1. `/api/v1/health/ready` responde 200.
2. Jobs que estavam em execução voltam à fila quando o lease vence, em até 60 segundos.
3. `GET /api/v1/audit/verify` confirma que a cadeia de auditoria está íntegra.
