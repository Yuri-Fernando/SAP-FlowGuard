# Roadmap

Estados: DONE, PARTIAL, NOT_RUN, NOT_SUPPORTED. A evidência de cada item entregue está em [`docs/audit/as_built.md`](docs/audit/as_built.md).

## Entregue na 0.2.0 (medido em 2026-12-28)

| Item | Estado |
|---|---|
| Escrita protegida, identidade e isolamento | DONE |
| Domínio de concessionárias, integração assíncrona e incidentes | DONE |
| Portal, carga, ensaios de falha e CI | DONE |
| Rastreamento | PARTIAL: só propagação de `traceparent` |
| Consumidor SQS e Lambda | PARTIAL: sem AWS real |
| Cobertura total dos ramos críticos | PARTIAL: 93,3% a 98,0% nos três arquivos |

## Próximo
1. Responder 503, e não 500, quando o banco está fora.
2. OpenTelemetry da API ao worker.
3. Limpeza de jobs, chamadas e chaves antigas.
4. Row-Level Security como segunda barreira.
5. Completar os ramos críticos sem teste.
6. Retirar o Redis do Compose ou usá-lo para o limite de requisições entre réplicas.

## Depende de terceiros

| Item | Estado | Falta |
|---|---|---|
| Leitura no SAP Sandbox | NOT_RUN | Chave de API |
| Provedor OIDC externo | NOT_RUN | Um provedor configurado |
| Execução dos workflows n8n | NOT_RUN | Uma instância n8n |
| Implantação na AWS | NOT_RUN | Conta, orçamento e autorização |
| Escrita em SAP real | NOT_SUPPORTED | Contrato de comunicação e testes de contrato |
