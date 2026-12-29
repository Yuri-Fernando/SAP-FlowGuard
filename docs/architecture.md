# Arquitetura

O FlowGuard é a fronteira de controle entre quem pede uma mudança e o SAP. A API concentra regras, permissões, aprovações, idempotência e auditoria. Quem agenda ou orquestra (n8n, hoje) só chama a API, então os controles continuam iguais se o orquestrador mudar.

## Componentes

```mermaid
flowchart LR
    P[Portal React] --> A[API FastAPI]
    N[n8n, opcional] --> A
    A --> DB[(PostgreSQL)]
    DB -->|outbox| W[Worker]
    W -->|fila de jobs| DB
    W -->|OData, CSRF, ETag| S[SAP simulado]
    A -->|leituras e escrita aprovada| S
    W -. opcional, não aplicado .-> Q[SQS e Lambda]
    A --> R[(Redis, só contadores)]
    A -. traces e métricas, opcionais .-> O[Coletor, Jaeger, Prometheus]
    W -. traces .-> O
```

| Processo | Faz | Não faz |
|---|---|---|
| API | Valida, autoriza, grava pedido e evento, executa escrita aprovada, serve o portal | Não envia pedidos ao SAP dentro da requisição |
| Worker | Publica eventos, envia ao SAP, retenta, abre incidentes | Não decide regra de negócio |
| Migração | Atualiza o esquema antes da subida | A API recusa subir com esquema velho |
| Carga | Cria os dados sintéticos quando o banco está vazio | Não toca num banco com dados |

O Redis guarda só os contadores do limite de requisições, comuns a todas as réplicas da API. Se ele cair, cada processo conta sozinho ([ADR-012](adr/012-limite-compartilhado.md)).

## Observabilidade
`docker compose --profile observability up` acrescenta coletor OpenTelemetry, Jaeger, Prometheus, Alertmanager e Grafana. O alerta sai do Prometheus, passa pelo Alertmanager e chega a um receptor local que guarda o que recebeu: não há aviso por e-mail nem por mensagem.

O `traceparent` fica gravado no outbox e no job. Por isso o trace continua no worker, mesmo que o envio aconteça horas depois.

## Caminho de um pedido
1. `POST /api/v1/orders` valida cliente, itens e chave de idempotência.
2. `confirm` muda o estado e grava o evento na mesma transação.
3. `allocations` reserva estoque com bloqueio de linha. Sem saldo, o pedido vai para `BACKORDER`.
4. O worker publica o evento, cria o job e chama o SAP com `command_id` igual ao `event_id`.
5. A resposta grava o documento SAP no pedido e um evento na linha do tempo.
6. `ship` e `deliver` seguem o mesmo caminho; a entrega gera a fatura.

## Caminho de uma escrita protegida
1. Uma exceção é detectada por regra determinística.
2. Uma pessoa pede aprovação para um comando exato: ação, recurso, conteúdo e ETag.
3. Outra pessoa decide.
4. A execução confere lista permitida, papel, repetição, flags e aprovação, nessa ordem, e só então chama o SAP.
5. O resultado fecha a chave. Sem resposta, a chave fica `UNKNOWN` até a reconciliação.

## Monitores da v0.1
`POST /runs/{o2c,p2p,fi}` lê documentos pelo provedor, converte para modelos canônicos, aplica as regras e grava as exceções. O conteúdo bruto do SAP não entra no modelo nem no banco.

## Decisões
As escolhas e alternativas estão em [`adr/`](adr/README.md). O que foi executado e o que não foi está em [`audit/as_built.md`](audit/as_built.md).
