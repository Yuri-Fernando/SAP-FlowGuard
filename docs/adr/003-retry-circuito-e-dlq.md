# ADR-003 · Retentativa, circuito por contagem e fila morta

**Estado:** aceita em 2026-12 e revista no mesmo mês depois de um ensaio de falha.

## Contexto
O SAP pode recusar por cota (429), ficar indisponível (5xx), perder a resposta depois de gravar ou rejeitar o conteúdo. Cada caso pede uma reação diferente.

## Decisão

| Situação | Repete? | Conta como tentativa? |
|---|---|---|
| Leitura com 429, 502, 503 ou 504 | Até 3 vezes, dentro de 60 s, respeitando `Retry-After` | não se aplica |
| Escrita que falhou com certeza | Pela fila, com espera dobrada e sorteio, até 300 s | Sim |
| Escrita sem resposta | Primeiro consulta o SAP pelo `command_id` | Sim |
| Circuito aberto | Pela fila, espera mínima de 15 s | Não: o SAP nem foi chamado |
| Conteúdo rejeitado | Não. Vai direto para `DEAD` | Sim |

- São 8 tentativas. Com a espera dobrada, cobrem perto de 3 minutos de SAP fora.
- O circuito abre com 5 falhas entre as últimas 10 chamadas, fica aberto 30 s e depois deixa passar uma chamada de teste.
- O GET que busca o token CSRF antes de cada POST só conta para o circuito quando falha.
- `DEAD` só volta à fila por ação de um administrador, com motivo registrado, e volta consultando o SAP antes de reenviar.

## Duas versões que não funcionaram
1. **Falhas seguidas.** O GET de CSRF dava certo antes de cada POST que falhava e zerava a contagem. O circuito nunca abria.
2. **Taxa de erro em 60 segundos.** Num ensaio com tráfego saudável logo antes da queda, os sucessos antigos diluíram a taxa: o circuito levou 29,2 s para abrir e 3 dos 6 pedidos esgotaram as tentativas.

A janela por contagem resolve os dois casos. O relato está em [RCA-001](../rca/RCA-001-circuito-que-nao-abria.md).

## Consequências
- Cada worker tem seu próprio circuito. O estado é publicado no banco a cada 5 s ou quando muda, e é esse que a API mostra.
- Uma queda maior que a soma das esperas manda jobs para `DEAD`. O [RB-002](../runbooks/RB-002-fila-morta.md) cobre a volta.
