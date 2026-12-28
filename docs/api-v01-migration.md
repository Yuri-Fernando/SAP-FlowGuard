# Migração da API v0.1 para `/api/v1`

As rotas antigas continuam no ar para o n8n e o painel antigo. Elas não recebem recursos novos.

## O que mudou de comportamento

| v0.1 | v0.2 |
|---|---|
| Nenhuma rota pedia identidade | Toda rota pede `Authorization: Bearer`. Leituras e `/runs` podem ficar abertas com `LEGACY_ANONYMOUS_ACCESS=true`, aceito só em `local` e `ci` |
| O nome de quem pede ou decide vinha no corpo | Vem do token; o campo do corpo deixou de existir |
| Aprovação ligada só à ação | Ligada ao comando inteiro: exceção, ação, recurso, conteúdo, ETag e concessionária |
| Erros em formato próprio | [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457), `application/problem+json`, com `request_id` |
| `POST /writebacks` repetia após falha | Mesma chave devolve o mesmo resultado; resultado incerto responde 504 e pede reconciliação |

## Correspondência

| Rota antiga | Rota nova |
|---|---|
| `GET /health` | `GET /api/v1/health/live` e `GET /api/v1/health/ready` |
| `GET /exceptions` | `GET /api/v1/exceptions` |
| `GET /approvals` | `GET /api/v1/approvals` |
| `POST /approvals` | `POST /api/v1/approvals` |
| `POST /approvals/{id}/decision` | `POST /api/v1/approvals/{id}/decision` |
| `POST /writebacks` | `POST /api/v1/writebacks/mock` |
| `GET /capabilities` | sem equivalente; continua na rota antiga |
| `POST /runs/{o2c,p2p,fi}` | sem equivalente; continua na rota antiga |

## Banco de dados
`python -m flowguard.migrate upgrade` adota um banco criado pela v0.1 sem apagar nada: a migração `0001` descreve o esquema antigo e a `0002` acrescenta o novo. Chaves de idempotência da v0.1 são reconhecidas e recusadas, porque não guardavam o conteúdo do comando.

O contrato completo está em [`openapi/flowguard-v1.json`](openapi/flowguard-v1.json).
