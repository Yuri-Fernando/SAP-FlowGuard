# RCA-004 · As tabelas sumiram ao ligar o RLS

| | |
|---|---|
| Origem | Defeito encontrado ao subir a stack, antes da versão 0.3.0 sair |
| Severidade | Crítica se tivesse saído: nenhuma requisição funcionava |
| Responsável | Manutenção do projeto |
| Estado | Corrigido, com teste que falha sem a correção |

## O que aconteceu
Os sete testes de isolamento passavam. Com a stack do Compose no ar, a primeira requisição, a do token, respondeu 500: `relation "flowguard_users" does not exist`.

## Causa raiz
O `search_path` do PostgreSQL começa com `"$user"`, que é resolvido a cada comando com o papel em uso. No Compose, as tabelas ficam num schema com o nome do usuário da aplicação. Quando a transação assumia o papel `flowguard_app`, `"$user"` passava a apontar para um schema que não existe, e as tabelas deixavam de ser encontradas.

## Por que os testes não viram
O banco de teste guardava as tabelas em `public`, que está no `search_path` de qualquer papel. O teste conferia a regra certa num ambiente diferente do real.

## Correção
1. O banco de teste passou a usar um schema com o nome do usuário, como no Compose. Os sete testes falharam.
2. Antes de trocar de papel, a transação fixa o `search_path` no schema em uso. Os sete voltaram a passar.

## Prevenção
A CI sobe a stack do README, abre o portal no navegador e roda os ensaios de falha. Um defeito que só aparece com a configuração real passa a reprovar a mudança.
