# Mudanças

## 0.3.0 · 2026-12-29

### Corrigido
- Banco fora respondia 500 nas rotas de dados. Agora é 503 com `Retry-After`.
- Datas saíam no fuso da sessão do banco. Agora sempre em UTC.
- Ao assumir o papel do RLS, as tabelas sumiam quando ficavam num schema com o nome do usuário, como no Compose. Achado antes de a versão sair ([RCA-004](docs/rca/RCA-004-tabelas-sumiram-com-rls.md)).
- O SAP simulado não devolvia `CancelledBillingDocument`. Quem apontou foi o verificador de contrato.
- Dois testes dependiam de máquina rápida ([RCA-005](docs/rca/RCA-005-testes-que-pediam-maquina-rapida.md)).

### Acrescentado
- Row-Level Security como segunda barreira entre concessionárias.
- Limite de requisições somado entre réplicas, no Redis.
- OpenTelemetry da API ao SAP, passando pela fila.
- Perfil `observability`: coletor, Jaeger, Prometheus, Alertmanager, Grafana e oito alertas, com ensaio que confere a entrega.
- Perfil `chaos`: falhas repetíveis no SAP simulado.
- Limpeza manual de jobs, eventos, chamadas e comandos vencidos.
- Verificador de contrato do SAP, só leitura, e [plano de teste](docs/plans/sap-sandbox-e-real.md) para SAP Sandbox e SAP real.
- Entrega dos resultados de teste ao QualityFabric, com conferência de commit e SHA-256.
- CI: mypy, gitleaks, quebra de contrato OpenAPI, SBOM, vulnerabilidades da imagem, ensaio de alertas e medição de qualidade e carga em runner limpo.
- `scripts/bootstrap.sh` e `bootstrap.ps1`, ADRs 010 a 012, RB-009, RCA-004 e RCA-005.

### Mudou
- O Redis, antes sem uso, passou a guardar os contadores do limite.
- `quality_report.py` mede nove suítes e grava JUnit, cobertura e manifesto em `artifacts/`.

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
