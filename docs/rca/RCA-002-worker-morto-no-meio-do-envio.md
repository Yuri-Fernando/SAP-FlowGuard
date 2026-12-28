# RCA-002 · Worker morto depois de o SAP gravar

| | |
|---|---|
| Origem | Ensaio de falha planejado, SAP simulado, dados sintéticos |
| Severidade | Seria crítica: o risco é cobrar duas vezes |
| Responsável | Manutenção do projeto |
| Estado | Comportamento confirmado; nada a corrigir |

## Pergunta do ensaio
Se o processo morre depois de o SAP gravar e antes de o FlowGuard saber, o pedido é enviado de novo?

## Linha do tempo medida

| Tempo | Evento |
|---|---|
| 0,0 s | O próximo envio será gravado pelo SAP, mas a resposta demora 8 s |
| 0,6 s | Job em execução; o SAP já gravou o documento |
| 2,4 s | Worker recebe SIGKILL |
| 3,9 s | Worker religado; o job ainda consta em execução |
| 11,6 s | O lease de 10 s vence; o novo worker consulta o SAP e conclui |

Fonte: [`failure_drills.json`](../evidence/failure_drills.json).

## Resultado
O SAP recebeu **uma** requisição e tem **um** documento. O job terminou na segunda tentativa, que foi uma consulta, não um reenvio.

## Por que funcionou
- Um job cujo lease venceu é tratado como "pode ter surtido efeito".
- Antes de reenviar, o worker pergunta ao SAP pelo `command_id`, que é o identificador do evento.

## O que isso não prova
- O lease do ensaio é de 10 s; o padrão é 60 s, e a recuperação demora na mesma proporção.
- Depende de o SAP permitir consultar por um identificador do cliente. O simulado permite. Num SAP real isso varia por API e precisa ser verificado antes de ligar a escrita.

## Prevenção
O ensaio roda na CI. O caso da resposta perdida sem queda de processo está em `test_lost_response_is_looked_up_not_resent`.
