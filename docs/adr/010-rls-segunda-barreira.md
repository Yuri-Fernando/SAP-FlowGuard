# ADR-010 · Row-Level Security como segunda barreira

**Estado:** aceita em 2026-12.

## Contexto
O isolamento entre concessionárias dependia de cada consulta lembrar do filtro. Uma rota nova que o esquecesse mostraria dados de outra concessionária, e nenhum teste existente falharia.

## Decisão
O filtro na aplicação continua. Além dele, dentro de uma requisição HTTP toda transação:
1. assume o papel `flowguard_app`, que não é dono das tabelas;
2. informa ao PostgreSQL o escopo de quem pediu (`flowguard.scope`).

As políticas comparam `dealer_id` com o escopo. As duas definições valem só até o fim da transação, então uma conexão devolvida ao pool não carrega o escopo de ninguém.

O escopo nasce vazio e só é ampliado depois de o token ser validado. Um erro no caminho mostra nada, em vez de tudo.

## Alternativas
- **Um banco por concessionária.** Isolamento mais forte, mas migrações e relatórios da rede ficariam muito mais caros para o tamanho deste projeto.
- **Um usuário do PostgreSQL por concessionária.** Acaba com o reaproveitamento de conexões.
- **`FORCE ROW LEVEL SECURITY` no usuário dono.** Quebraria o worker, a carga e as migrações, que precisam enxergar a rede inteira.

## Consequências
- Um teste remove o filtro de uma rota e confirma que nada vaza.
- Worker, carga e migrações rodam sem limite de propósito. Um defeito neles não é contido pelo RLS.
- Quem tiver a senha do banco continua vendo tudo. O RLS protege contra erro de programação, não contra credencial roubada.
- SQLite, usado só em testes de unidade, não tem RLS.
- Cada transação faz uma ida a mais ao banco. O efeito está na [medição de carga](../evidence/load.json).
