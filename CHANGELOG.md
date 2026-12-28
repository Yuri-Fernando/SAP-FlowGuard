# Mudanças

## 0.2.0 · 2026-12-28

### Corrigido
Os seis primeiros foram reproduzidos na v0.1 por script antes da correção ([saída](docs/audit/baseline_defects.txt)); o último foi visto na leitura do código.
- Cinco chamadas simultâneas com a mesma chave gravavam cinco vezes.
- A mesma chave com outro conteúdo devolvia o resultado antigo.
- Quem pedia a aprovação podia aprovar, e a aprovação de uma fatura liberava outra.
- Uma ação fora da lista permitida chegava ao provedor SAP.
- O link da próxima página podia apontar para qualquer endereço, inclusive o de metadados da nuvem.
- O identificador da exceção mudava na segunda detecção e deixava de ser encontrado.
- Falhas de escrita não eram auditadas, embora o README dissesse que sim.

### Acrescentado
- Identidade por JWT, papéis por concessionária e isolamento garantido por chave composta.
- Pedidos, estoque, entregas e faturas em `/api/v1`, com cursor, exportação CSV e erros RFC 9457.
- Outbox, fila com lease, worker, circuito, fila morta e retorno controlado.
- Regras DO001 a DO006, incidentes com causa raiz obrigatória e assistente que só explica.
- Portal React com seis visões, tema escuro e layout para tela estreita.
- Migrações Alembic que adotam um banco da v0.1.
- Dados sintéticos reproduzíveis e gabarito independente das regras.
- Testes em PostgreSQL, ponta a ponta, carga e três ensaios de falha.
- Transporte SQS e Terraform validados sem conta.
- ADRs, RCAs, oito runbooks e dicionário de dados.

### Mudou
- Todas as rotas pedem token. Ver [migração](docs/api-v01-migration.md).
- A API não cria mais tabelas ao subir; a migração é um passo separado.
- O limite de tentativas do worker é 8.

## 0.1.0 · 2026-10-03
- API com monitores O2C, P2P e FI, SAP simulado, painel, workflows n8n e notebook.
