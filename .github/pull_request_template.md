## O que muda e por quê

## Como foi verificado
<!-- Comando e resultado. "Não testei X" também é resposta. -->

## Conferir
- [ ] Correção de defeito traz um teste que falhava antes.
- [ ] Tabela nova com `dealer_id` tem política de RLS e GRANT na própria migração.
- [ ] Rota nova tem papel exigido e filtro por concessionária.
- [ ] Nada de credencial, dado pessoal ou número de documento em log, métrica ou trace.
- [ ] Se a API mudou, `docs/openapi/flowguard-v1.json` foi exportado de novo.
- [ ] Números citados na documentação vêm de um arquivo em `docs/evidence`.
- [ ] A escrita em SAP real continua desligada.
