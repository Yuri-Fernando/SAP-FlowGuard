# ADR-004 · Identidade no token, autorização no banco

**Estado:** aceita em 2026-12.

## Contexto
A v0.1 não tinha autenticação: quem chamava informava o próprio nome no corpo, e a mesma pessoa podia pedir e aprovar.

## Decisão
- O JWT (RS256 ou ES256, com emissor, audiência, `exp` e `nbf` obrigatórios) prova só quem é a pessoa. `none` e HMAC são recusados.
- Papéis e concessionárias vêm de `flowguard_user_roles`. Papéis escritos no token são ignorados. Revogar vale na próxima requisição.
- Toda tabela de negócio carrega `dealer_id`, e as chaves estrangeiras são compostas (`order_id`, `dealer_id`). O banco recusa um item que aponte para pedido de outra concessionária, mesmo se o código errar.
- Recurso de outra concessionária responde 404, não 403, para não confirmar que ele existe.
- Quem pediu uma aprovação não pode decidi-la, seja qual for o papel.
- Identidade de demonstração usa chave RSA só em memória e é recusada quando `ENVIRONMENT=production`.

## Alternativas
- **Papéis no token.** Revogar só valeria quando o token expirasse.
- **Row-Level Security do PostgreSQL.** Seria uma segunda barreira útil. Não foi feita; as chaves compostas e os testes entre concessionárias cobrem a primeira versão.

## Consequências
Cada requisição faz uma consulta a mais. Na carga medida, a listagem ficou em 19,3 ms no p95 com essa consulta incluída.
