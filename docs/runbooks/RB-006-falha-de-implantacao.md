# RB-006 · Versão nova com problema

**Sinais.** API não fica pronta, aumento de 5xx por rota, testes E2E falhando depois da troca.

## Decisão

| Situação | Caminho |
|---|---|
| Código com defeito e schema igual | Voltar para a imagem anterior |
| Migration só adicionou tabela ou coluna | Voltar a imagem; o schema novo pode ficar |
| Migration removeu ou transformou dados | Corrigir para a frente; voltar perderia dados |
| Defeito que altera pedido, fatura ou auditoria | Parar o worker e a escrita antes de qualquer outra coisa |

## Passos para voltar
1. `docker compose stop worker`.
2. Suba a imagem anterior da API.
3. Se o schema precisar voltar: `python -m flowguard.migrate downgrade 0001`. **Isso apaga as tabelas do DealerOps.** Só em ambiente descartável ou com backup conferido.
4. Suba o worker da mesma versão da API.

A API compara o schema com o código ao subir e não atende se forem diferentes. Uma versão antiga sobre schema novo, portanto, também não sobe: planeje o downgrade ou a correção para a frente.

## Verificação
Pronta, sem 5xx novos, fila andando e um pedido de ponta a ponta concluído.
