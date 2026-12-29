# ADR-011 · Trace da requisição ao SAP, sem identificadores

**Estado:** aceita em 2026-12.

## Contexto
A v0.2 propagava o `traceparent`, mas ninguém o gravava. Para saber por que um pedido demorou, era preciso cruzar à mão o log da API, a tabela de jobs e o log do SAP.

## Decisão
- OpenTelemetry na API, no worker e no cliente SAP. O `traceparent` fica gravado no outbox e no job, e por isso o trace atravessa a fila.
- A exportação é opcional: sem `OTEL_EXPORTER_OTLP_ENDPOINT`, nada sai do processo.
- Os spans são criados à mão, em poucos pontos. A instrumentação automática registraria a URL completa e o SQL, que podem conter número de documento.
- Nenhum span leva concessionária, cliente, pedido nem mensagem de exceção. Só rota, código HTTP, tentativa e o tipo do erro.

## Alternativas
- **Instrumentação automática de FastAPI, SQLAlchemy e httpx.** Mais detalhe com menos código, e o risco descrito acima.
- **Só log com `correlation_id`.** Já existe e continua. Não mostra em que trecho o tempo foi gasto.

## Consequências
- Um pedido aparece como um trace só, da confirmação ao POST no SAP simulado. O [ensaio](../evidence/observability_drill.json) confere isso no Jaeger.
- Falta de detalhe por consulta: um SQL lento aparece como tempo da rota.
- Toda requisição é amostrada. Com volume alto, a amostragem deve ser feita no coletor.
- O coletor fora do ar não derruba a API: os spans são descartados.
