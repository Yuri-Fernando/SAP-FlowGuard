# ADR-006 · O painel lê SQL direto

**Estado:** aceita em 2026-12.

## Contexto
O portal mostra indicadores, séries, funil e comparação entre concessionárias.

## Decisão
As consultas agregam as tabelas transacionais na hora, com índices para os filtros usados. Cada função em [`metrics.py`](../../src/flowguard/dealerops/metrics.py) documenta numerador e denominador. Não há cache nem projeção.

## Evidência
Com 1.600 pedidos e 2.890 jobs, a visão geral respondeu em 33,3 ms no p95 durante a carga ([`load.json`](../evidence/load.json)); os planos estão em [`explain.txt`](../evidence/explain.txt).

## Quando rever
Se o p95 da visão geral passar de 500 ms com volume real, criar uma tabela diária por concessionária. Uma projeção antes disso acrescentaria atraso e uma segunda fonte de verdade sem necessidade medida.
