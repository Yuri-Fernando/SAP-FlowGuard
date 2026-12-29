# ADR-012 · Limite de requisições compartilhado no Redis

**Estado:** aceita em 2026-12.

## Contexto
O Redis estava no Compose sem uso. O limite de requisições ficava na memória de cada processo: com três réplicas, o limite real era três vezes o configurado.

## Decisão
- Com `REDIS_URL`, todas as réplicas contam na mesma chave, por cliente e por minuto.
- O endereço do cliente não é guardado: a chave é um resumo que muda a cada minuto e expira.
- Se o Redis não responder em 0,25 s, o processo passa a contar sozinho por 5 s e tenta de novo.

## Alternativas
- **Recusar tudo sem Redis.** Uma dependência auxiliar derrubaria a API inteira.
- **Liberar tudo sem Redis.** Bastaria derrubar o Redis para tentar senhas à vontade.
- **Contar no PostgreSQL.** Uma escrita por requisição, no recurso mais disputado.
- **Só no gateway da nuvem.** Continua recomendado em produção, mas a stack local ficaria sem limite.

## Consequências
- O Redis guarda apenas contadores. Perder os dados dele zera o minuto corrente e nada mais.
- Sem Redis, o limite volta a ser por réplica. É pior que o normal e melhor que nenhum.
- A janela é fixa: um cliente pode somar até duas vezes o limite na virada do minuto.
