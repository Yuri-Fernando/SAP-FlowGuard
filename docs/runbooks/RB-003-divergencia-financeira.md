# RB-003 · Divergência entre pedido, entrega, fatura e contabilidade

**Sinais.** Exceções `DO001` a `DO006` e incidentes com origem `rules`.

| Regra | O que foi encontrado |
|---|---|
| DO001 | Entrega concluída há mais de 5 dias e sem fatura |
| DO002 | Fatura sem documento contábil |
| DO003 | Entrega aberta depois da data prevista |
| DO004 | Pedido parado por falta de estoque |
| DO005 | Quantidade entregue diferente da pedida |
| DO006 | Mesma referência de fatura em pedidos diferentes |

**Impacto.** Receita não cobrada, cobrança errada ou fechamento contábil incompleto. O valor em risco é o valor do pedido (DO001, DO003, DO004), da fatura (DO002, DO006) ou da diferença (DO005). Não é uma estimativa de perda.

## Diagnóstico
1. Abra a exceção e leia a evidência: ela mostra os números comparados.
2. Compare pedido, entrega e fatura na linha do tempo do pedido.
3. Em DO006, trate como possível cobrança em dobro até provar o contrário.

## Mitigação
- O FlowGuard não corrige documento contábil. A correção é feita por uma pessoa, no SAP, pelo processo oficial.
- Para as ações simuladas, peça a aprovação com o comando completo. Outra pessoa decide.

## Verificação
Rode a detecção de novo (`POST /api/v1/integrations/sync-orders`). A exceção corrigida muda para `RESOLVED` sozinha. Se continuar aberta, o dado de origem não mudou.
