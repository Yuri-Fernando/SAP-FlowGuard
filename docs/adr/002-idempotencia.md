# ADR-002 · Idempotência com reserva e hash do comando

**Estado:** aceita em 2026-12. Substitui a tabela `flowguard_idempotency` da v0.1, mantida só para leitura.

## Contexto
Na v0.1, cinco chamadas simultâneas com a mesma chave gravaram cinco vezes, e a mesma chave com outro conteúdo devolvia o resultado antigo. A saída está em [`docs/audit/baseline_defects.txt`](../audit/baseline_defects.txt).

## Decisão
1. A chave primária é (`dealer_id`, `idempotency_key`). A primeira chamada insere a linha como `IN_PROGRESS`; as outras encontram a linha e não executam.
2. A linha guarda o hash do comando inteiro. Mesma chave com hash diferente responde 409.
3. Estados: `IN_PROGRESS`, `COMPLETED`, `FAILED` e `UNKNOWN`. `UNKNOWN` responde 504 e só sai desse estado pela reconciliação, que pergunta ao SAP se o comando existe.
4. A reserva da chave e o consumo da aprovação acontecem na mesma transação.
5. Validade padrão de 24 horas; o lease de execução é de 120 segundos.

## Alternativas
- **Redis com `SET NX`.** Perder o Redis perderia a proteção contra escrita dupla, e o consumo da aprovação ficaria fora da transação.
- **Reenviar depois de timeout.** É exatamente o que cria o documento duplicado.

## Consequências
- Quem recebe 504 precisa reconciliar. É um passo a mais, e é proposital.
- Depois de 24 horas a chave pode ser reutilizada: ela protege contra repetição, não é registro permanente. O registro permanente é a auditoria.
