# ADR-001 · Monólito modular com worker separado

**Estado:** aceita em 2026-12.

## Contexto
A v0.1 era uma API FastAPI com regras O2C, P2P e FI. A v0.2 acrescenta pedidos, estoque, entregas, faturas, integração assíncrona, incidentes e um portal. Todos esses dados participam das mesmas transações: confirmar um pedido reserva estoque, grava o evento e agenda a integração.

## Decisão
Um pacote (`src/flowguard`), um banco e dois processos: API e worker. O domínio de concessionárias fica em `flowguard/dealerops` e só conversa com o resto por `persistence`, `providers` e `security`.

## Alternativas
- **Microsserviços.** Transformariam a reserva de estoque numa transação distribuída, sem ganho para uma equipe e um banco.
- **Worker dentro da API.** Um pico de leitura atrasaria a integração, e reiniciar a API interromperia envios.

## Consequências
- API e worker escalam e reiniciam em separado; os ensaios matam um sem derrubar o outro.
- Uma migração de esquema afeta os dois processos, por isso ela roda num passo próprio antes da subida.
