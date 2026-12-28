# ADR-008 · O assistente explica e nunca age

**Estado:** aceita em 2026-12.

## Decisão
O assistente de incidentes junta eventos, erros de integração, janela de chamadas e runbook, e devolve hipóteses com o que conferir. Ele é determinístico e não chama modelo de linguagem.

As ferramentas disponíveis fazem só `SELECT`. O objeto não recebe o cliente SAP, o serviço de escrita nem o repositório, então não existe caminho de código dele para uma escrita. O texto dos incidentes é tratado como dado não confiável: é citado, já mascarado, e nunca interpretado como instrução.

## Alternativa
Um modelo de linguagem escreveria um texto melhor, mas traria custo, variação entre execuções e uma superfície de injeção de instruções. Se for incluído, entra depois destas mesmas ferramentas e com a mesma ausência de escrita.
