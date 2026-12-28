# ADR-005 · Outbox transacional

**Estado:** aceita em 2026-12.

## Contexto
Confirmar um pedido muda o banco e precisa avisar o SAP. Chamar o SAP dentro da requisição prende a pessoa à disponibilidade dele; publicar numa fila depois do commit perde o aviso se o processo cair no meio.

## Decisão
O evento é gravado em `flowguard_outbox` na mesma transação do pedido. O worker publica e só depois marca como publicado. Uma queda entre os dois passos reenvia o evento, e a fila descarta a repetição porque `event_id` é único.

O mesmo `event_id` vira o `command_id` enviado ao SAP simulado, que reconhece repetição. A entrega é "pelo menos uma vez"; o efeito único vem dessas duas chaves.

A fila é a tabela `flowguard_jobs`, lida com `FOR UPDATE SKIP LOCKED`. Cada job em execução tem um lease e um código de posse: um worker atrasado não consegue fechar o job que outro já assumiu.

## Alternativas
- **Kafka ou RabbitMQ.** Mais um componente para operar e o mesmo problema de publicação dupla.
- **SQS direto.** Existe como transporte opcional (`SQS_QUEUE_URL`), depois da outbox. Não a substitui.

## Consequências
- Um SAP real só teria o efeito único se aceitasse um identificador de comando ou permitisse consulta por referência externa. Isso precisa ser confirmado em cada API antes de ligar o modo live.
- A tabela de jobs cresce sem limpeza automática. Está no roadmap.
