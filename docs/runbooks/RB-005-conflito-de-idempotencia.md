# RB-005 · Conflito de chave de idempotência (HTTP 409 ou 504)

**Sinais.** Resposta 409 ou 504 em pedido ou escrita; repetição do mesmo `Idempotency-Key`.

**Impacto.** O comando novo não foi executado. O anterior continua valendo.

## Diagnóstico
O texto do erro diz qual é o caso:

| Caso | Significado | O que fazer |
|---|---|---|
| Chave usada com outro conteúdo | O cliente reaproveitou a chave | Gerar uma chave nova para o comando novo |
| Comando em andamento | A primeira chamada ainda não terminou | Esperar e repetir a mesma chamada |
| Resultado incerto (HTTP 504) | O SAP não respondeu a tempo | `POST /api/v1/writebacks/{chave}/reconcile` |

## Mitigação
- Nunca apague a linha da chave para liberar o comando. Isso remove a única proteção contra a escrita dupla.
- Em resultado incerto, a reconciliação pergunta ao SAP se o comando existe e fecha o caso com a resposta.

## Verificação
A auditoria mostra uma única execução para a chave, e o SAP tem um único documento.
