# Dicionário de dados

Valores monetários são `NUMERIC`, datas têm fuso e toda tabela de negócio carrega `dealer_id`. Definição em [`tables.py`](../src/flowguard/tables.py); migrações em [`migrations/versions`](../migrations/versions).

## Negócio

| Tabela | Uma linha é | Regras garantidas pelo banco |
|---|---|---|
| `flowguard_dealers` | Uma concessionária | `code` único |
| `flowguard_customers` | Um cliente de uma concessionária | |
| `flowguard_products` | Uma peça ou máquina | `sku` único; preço não negativo |
| `flowguard_stock` | Saldo de um produto numa concessionária | `reserved` entre 0 e `on_hand`: não se reserva o que não existe |
| `flowguard_orders` | Um pedido | `external_reference` única por concessionária; o cliente precisa ser da mesma concessionária |
| `flowguard_order_items` | Um item de pedido | Quantidade positiva; mesma concessionária do pedido |
| `flowguard_deliveries` | Uma entrega | Situação numa lista fechada |
| `flowguard_delivery_items` | Quantidade entregue de um item | Liga entrega e item da mesma concessionária |
| `flowguard_invoices` | Uma fatura | `document_ref` pode repetir de propósito: DO006 detecta a repetição |
| `flowguard_order_events` | Um fato na vida do pedido | Só recebe inserção |

Estados do pedido:

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> VALIDATED
    VALIDATED --> CONFIRMED
    CONFIRMED --> ALLOCATED
    CONFIRMED --> BACKORDER
    BACKORDER --> ALLOCATED
    ALLOCATED --> SHIPPED
    SHIPPED --> DELIVERED
    DRAFT --> CANCELLED
    VALIDATED --> CANCELLED
    CONFIRMED --> CANCELLED
    BACKORDER --> CANCELLED
    ALLOCATED --> CANCELLED
```

## Integração

| Tabela | Uma linha é | Observação |
|---|---|---|
| `flowguard_outbox` | Um evento gravado junto com a mudança de negócio | `published_at` vazio = ainda não publicado; `traceparent` liga o evento ao trace da requisição |
| `flowguard_jobs` | Um envio ao SAP | `event_id` único; estados `PENDING`, `IN_PROGRESS`, `RETRY`, `UNKNOWN`, `SUCCEEDED`, `DEAD` |
| `flowguard_upstream_calls` | Uma chamada HTTP ao SAP | Código e duração; sem conteúdo |
| `flowguard_workers` | O último sinal de vida de um worker | Traz o estado do circuito daquele processo |

## Controle

| Tabela | Uma linha é | Observação |
|---|---|---|
| `flowguard_users`, `flowguard_user_roles` | Uma pessoa e seus papéis | Papel sem concessionária vale para todas |
| `flowguard_exceptions` | Um problema detectado | Impressão digital única: detectar de novo não duplica |
| `flowguard_approvals` | Um pedido de aprovação | Guarda o hash do comando e só é usado uma vez |
| `flowguard_commands` | Uma chave de idempotência | Ver [ADR-002](adr/002-idempotencia.md) |
| `flowguard_audit_events` | Um fato auditado | Cada linha guarda o hash da anterior; `/api/v1/audit/verify` confere a cadeia |
| `flowguard_incidents`, `flowguard_incident_events` | Um incidente e sua história | Resolver exige causa raiz e prevenção |
| `flowguard_datasets` | A carga sintética ativa | Semente, contagens e hash por tabela |
| `flowguard_idempotency` | Uma chave da v0.1 | Só leitura |

## Quem vê o quê, e por quanto tempo
Dentro de uma requisição, políticas de Row-Level Security comparam o `dealer_id` da linha com o escopo de quem pediu. Worker, carga e migrações não passam por elas ([ADR-010](adr/010-rls-segunda-barreira.md)).

Nada é apagado sozinho. A limpeza de jobs, eventos publicados, chamadas ao SAP e comandos vencidos é manual e conta antes de apagar ([RB-009](runbooks/RB-009-retencao.md)). Pedidos, faturas, incidentes e auditoria nunca entram nela.

## Indicadores

| Indicador | Cálculo |
|---|---|
| Taxa de exceção | Pedidos não cancelados com ao menos uma exceção aberta ÷ pedidos não cancelados do período |
| Entregas no prazo | Entregas concluídas até a data prevista ÷ entregas concluídas no período |
| Prazo de entrega | Média entre validação do pedido e entrega concluída |
| Valor em risco | Soma do valor das exceções abertas. Um pedido com duas exceções conta duas vezes |
| MTTA | Média entre abertura e reconhecimento |
| MTTR | Média entre abertura e resolução, só de incidentes resolvidos |
