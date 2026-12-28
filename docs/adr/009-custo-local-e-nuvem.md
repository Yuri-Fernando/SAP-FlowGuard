# ADR-009 · Local por padrão, nuvem opcional

**Estado:** aceita em 2026-12.

## Decisão
A stack inteira sobe com Docker Compose, sem conta em nuvem. O diretório [`infrastructure/aws`](../../infrastructure/aws) descreve só a parte que se beneficia da nuvem: fila SQS, fila morta, consumidor Lambda, permissões mínimas e alarme.

O Terraform foi validado com `fmt`, `validate` e três testes com provedor simulado. **Nunca houve `apply`**, e não há estimativa de custo no repositório porque nenhum preço foi consultado.

Banco, rede privada e API pública ficaram de fora porque cobram mesmo parados.

## Consequências
Falta ao caminho AWS a imagem com o runtime da Lambda e uma execução real. O consumidor foi testado no PostgreSQL com mensagens montadas à mão, no formato do SQS.
