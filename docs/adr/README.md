# Decisões de arquitetura

| ADR | Decisão | Estado |
|---|---|---|
| [001](001-monolito-modular.md) | Um monólito modular com um worker separado | Aceita |
| [002](002-idempotencia.md) | Idempotência com reserva no PostgreSQL e hash do comando | Aceita |
| [003](003-retry-circuito-e-dlq.md) | Retentativa, circuito por contagem e fila morta | Aceita, revista após ensaio |
| [004](004-identidade-e-tenancy.md) | Token prova identidade; papéis e concessionária vêm do banco | Aceita |
| [005](005-outbox.md) | Outbox transacional antes da fila | Aceita |
| [006](006-leitura-do-painel.md) | Painel lê SQL direto, sem projeção materializada | Aceita |
| [007](007-modos-sap.md) | SAP simulado para escrita, sandbox para leitura, live desligado | Aceita |
| [008](008-assistente-explica-nao-age.md) | O assistente explica e nunca age | Aceita |
| [009](009-custo-local-e-nuvem.md) | Tudo roda local; a nuvem é opcional e não foi aplicada | Aceita |
| [010](010-rls-segunda-barreira.md) | Row-Level Security como segunda barreira entre concessionárias | Aceita |
| [011](011-telemetria.md) | Trace da requisição ao SAP, sem identificadores | Aceita |
| [012](012-limite-compartilhado.md) | Limite de requisições compartilhado no Redis | Aceita |
