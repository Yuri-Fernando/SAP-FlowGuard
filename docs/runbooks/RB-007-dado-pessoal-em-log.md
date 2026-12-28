# RB-007 · Possível dado pessoal ou segredo em log

**Sinais.** Alguém encontra e-mail, CPF, CNPJ, token ou senha em log, incidente, exportação ou auditoria.

A sanitização cobre esses formatos em mensagens de erro, incidentes e auditoria, e os testes provam os formatos conhecidos. Um formato novo pode passar.

## Contenção
1. Não copie o valor para chat, chamado ou commit. Refira-se ao `request_id`.
2. Se for credencial, troque-a agora. Apagar o log não desfaz a exposição.
3. Restrinja o acesso ao destino do log.

## Correção
1. Descubra a origem pelo `correlation_id`.
2. Acrescente o formato a `src/flowguard/sanitize.py` e um caso em `tests/unit/test_policies.py`.
3. Remova o dado do log pelo procedimento de quem opera o destino, com registro de quem, quando e por quê.
4. A auditoria é encadeada por hash. Editar uma linha quebra a verificação: registre a exceção em vez de reescrever a cadeia.

## Verificação
O teste novo falha sem a correção e passa com ela. Uma busca no destino do log não encontra mais o formato.
