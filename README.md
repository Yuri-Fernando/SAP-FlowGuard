# 🛡️ SAP FlowGuard — torre de controle que detecta divergências entre vendas, compras e contabilidade e protege cada escrita de volta ao SAP

### Python · FastAPI · SQLAlchemy · Alembic · PostgreSQL · React · TypeScript · OData V2/V4 · Docker · Playwright · k6 · Terraform · n8n

[![ci](https://github.com/Yuri-Fernando/SAP-FlowGuard/actions/workflows/ci.yml/badge.svg)](https://github.com/Yuri-Fernando/SAP-FlowGuard/actions/workflows/ci.yml)
![testes](https://img.shields.io/badge/testes-171-0a8a0a)
![cobertura](https://img.shields.io/badge/cobertura%20de%20linhas-90%2C4%25-2a78d6)
![p95](https://img.shields.io/badge/p95%20da%20lista%20(local)-19%2C3%20ms-c8742a)
![versão](https://img.shields.io/badge/vers%C3%A3o-v0.2.0-4a5563)
![license](https://img.shields.io/badge/license-MIT-4a5563)

## Status

🟡 **MVP técnico funcional — validado localmente contra SAP simulado e dados sintéticos.** São 171 testes sem falha, incluindo PostgreSQL real e navegador, um ensaio de carga e três ensaios de falha com linha do tempo gravada.

Não é um sistema em produção. A escrita em SAP real está desligada de propósito, a parte de nuvem nunca foi aplicada e os workflows n8n nunca rodaram numa instância real.

| Área | Estado | Evidência |
|---|---|---|
| Escrita protegida e idempotente | DONE | [`test_writeback.py`](tests/integration/test_writeback.py), 20 testes em PostgreSQL |
| Identidade, papéis e isolamento por concessionária | DONE | [`test_dealerops.py`](tests/integration/test_dealerops.py) |
| Integração assíncrona com recuperação de falhas | DONE | [`failure_drills.json`](docs/evidence/failure_drills.json) |
| Portal web | DONE | 5 testes de unidade e 9 ponta a ponta |
| Rastreamento distribuído | PARTIAL | Só `traceparent`, sem OpenTelemetry |
| SQS e Lambda | PARTIAL | Testado sem AWS |
| Nuvem, SAP Sandbox com chave, n8n | NOT_RUN | |
| Escrita em SAP real | NOT_SUPPORTED | [ADR-007](docs/adr/007-modos-sap.md) |

A lista completa está em [`docs/audit/as_built.md`](docs/audit/as_built.md).

---

## Descrição / Contexto

Em empresas que usam SAP S/4HANA, vendas (SD), compras (MM) e contabilidade (FI) são integradas dentro do ERP, mas o dia a dia ainda produz divergências entre elas. Uma fatura de venda pode não gerar lançamento contábil. Uma nota de fornecedor pode chegar com preço acima do pedido de compra. Um lançamento duplicado pode passar pela conferência manual. Muitas vezes alguém só percebe dias depois, numa conciliação em planilha.

O **SAP FlowGuard** lê os documentos, aplica regras determinísticas e transforma cada divergência numa exceção com evidência, severidade e valor em risco. Se a correção exige escrever no SAP, ela passa por aprovação de outra pessoa, ligada àquele comando exato.

A versão 0.2 acrescenta o **DealerOps**, um caso completo de uma rede fictícia de concessionárias de máquinas e peças: pedido, reserva de estoque, entrega, faturamento, envio assíncrono ao SAP, incidentes e um portal.

Nenhuma decisão financeira é tomada por inteligência artificial. O projeto inteiro roda sem conta paga: um SAP simulado reproduz paginação OData V2 e V4, token CSRF, ETag, limite de cota, indisponibilidade e resposta perdida.

---

## 🧭 Origem do Projeto

O projeto partiu de uma definição técnica escrita antes do código e mantida no repositório ([`SAP_FlowGuard_Definicao_Completa_Programa_2026-10-02.txt`](SAP_FlowGuard_Definicao_Completa_Programa_2026-10-02.txt)).

A v0.1 (outubro de 2026) tinha monitores O2C, P2P e FI, um SAP simulado e uma escrita que se dizia protegida. Antes de ampliar, a v0.2 começou por uma auditoria: um script tentou quebrar cada proteção da v0.1. Várias quebraram ([saída completa](docs/audit/baseline_defects.txt)).

1. Cinco chamadas simultâneas com a mesma chave de idempotência gravaram cinco vezes.
2. A mesma chave com outro conteúdo devolvia o resultado do comando anterior.
3. Quem pedia uma aprovação podia aprovar a si mesmo, e a aprovação da fatura A liberava a fatura Z.
4. Uma ação fora da lista permitida chegava ao provedor SAP.
5. O link da próxima página, vindo do servidor, podia apontar para o endereço de metadados da nuvem, e era seguido.
6. Depois da segunda detecção, o identificador da exceção mostrado na lista não era mais encontrado.

Essas conclusões definiram a ordem do trabalho: primeiro a escrita segura, depois identidade e isolamento, depois o domínio novo, e só então a interface.

---

## 🎯 Objetivo

- Encontrar divergências entre módulos com regras que qualquer pessoa consegue ler e conferir.
- Garantir que um comando aprovado seja executado uma vez, exatamente como foi aprovado.
- Continuar aceitando pedidos quando o SAP está fora e entregar tudo quando ele volta, sem duplicar.
- Impedir que uma concessionária veja ou altere dados de outra, com garantia no banco e não só no código.
- Tornar cada falha explicável: incidente, evidência, runbook e causa raiz obrigatória.
- Dizer com clareza o que foi testado e o que não foi.

---

## 🔬 Linha de Pesquisa / Desenvolvimento

Integração com ERP · consistência em sistemas distribuídos (outbox, idempotência, lease) · autorização por escopo · detecção de divergência financeira por regras · confiabilidade medida por ensaio de falha · observabilidade · interfaces operacionais

---

## 🏗️ Arquitetura

```mermaid
flowchart LR
    P[Portal React] --> A[API FastAPI]
    N[n8n, opcional] --> A
    A -->|pedido e evento<br/>na mesma transação| DB[(PostgreSQL)]
    DB -->|outbox e fila| W[Worker]
    W -->|CSRF, ETag, command_id| S[SAP simulado]
    A -->|leituras e<br/>escrita aprovada| S
    W -->|resultado, incidentes| DB
```

São dois processos sobre um banco. A API nunca envia pedidos ao SAP dentro da requisição de quem está usando o portal; isso é trabalho do worker. Assim, um SAP lento não trava a tela.

| Módulo | Função | Teste |
|---|---|---|
| [`services.py`](src/flowguard/services.py) | Aprovação, escrita protegida e reconciliação | `test_writeback.py`, `test_write_safety.py` |
| [`security.py`](src/flowguard/security.py) | Token, papéis e escopo por concessionária | `test_policies.py`, `test_dealerops.py` |
| [`persistence.py`](src/flowguard/persistence.py) | Reserva da chave, auditoria encadeada, exceções | `test_writeback.py` |
| [`providers/`](src/flowguard/providers) | Cliente OData, circuito e modos SAP | `test_odata_client.py` |
| [`rules/engine.py`](src/flowguard/rules/engine.py) | Regras O2C, P2P e FI sobre documentos SAP | `test_rules.py` |
| [`dealerops/orders.py`](src/flowguard/dealerops/orders.py) | Pedido, reserva de estoque, entrega | `test_dealerops.py` |
| [`dealerops/worker.py`](src/flowguard/dealerops/worker.py) | Outbox, fila, lease, fila morta | `test_dealerops.py`, ensaios |
| [`dealerops/incidents.py`](src/flowguard/dealerops/incidents.py) | Regras DO001 a DO006 e incidentes | `test_dealerops.py` |
| [`dealerops/assistant.py`](src/flowguard/dealerops/assistant.py) | Explicação de incidentes, só leitura | `test_dealerops.py` |
| [`apps/dealer-web`](apps/dealer-web) | Portal | Vitest e Playwright |
| [`mock_sap/`](mock_sap) | SAP simulado com injeção de falhas | Usado por todos |

As decisões e alternativas descartadas estão nos [nove ADRs](docs/adr/README.md).

### Modos de execução (`SAP_MODE`)

| Modo | Leitura | Escrita | Uso |
|---|---|---|---|
| `mock` | SAP simulado | SAP simulado, com todas as travas | Padrão, sem credencial |
| `sandbox` | SAP Business Accelerator Hub | Recusada | Conferir leitura contra a sandbox pública |
| `hybrid` | SAP Business Accelerator Hub | SAP simulado, identificado como simulado | Ler real, escrever simulado |
| `live` | Recusa | Recusa | Desligado: a aplicação não inicia nesse modo |

`sandbox` e `hybrid` pedem `SAP_API_KEY`. Nesta revisão eles foram testados só com respostas simuladas.

---

## ⚙️ Funcionamento

### Um pedido, do portal ao SAP

1. O portal envia o pedido com uma chave de idempotência. Um clique duplo cria um pedido só.
2. A confirmação muda o estado e grava o evento de integração na mesma transação.
3. A alocação reserva estoque com bloqueio de linha. Sem saldo, o pedido espera como `BACKORDER`.
4. O worker publica o evento, cria o job e chama o SAP com um identificador de comando.
5. O número do documento SAP volta para o pedido e aparece na linha do tempo.
6. A expedição e a entrega seguem o mesmo caminho. A entrega gera a fatura.

### Quando algo falha

| O que acontece | O que o FlowGuard faz |
|---|---|
| SAP responde 503 | Espera e tenta de novo; depois de 5 falhas em 10 chamadas, o circuito abre |
| SAP limita chamadas (429) | Respeita o tempo pedido em `Retry-After` |
| A resposta se perde depois do envio | Pergunta ao SAP se o comando existe antes de reenviar |
| O worker morre no meio | O lease vence, outro worker assume e também pergunta antes |
| O SAP rejeita o conteúdo | O job vai para a fila morta e abre um incidente crítico |
| O banco cai | Nada é executado; a API avisa que não está pronta e volta sozinha |

### Uma escrita protegida

```text
pedido de escrita
   ↓ ação está na lista permitida?          não → 403
   ↓ a pessoa tem o papel, nesta empresa?   não → 403 ou 404
   ↓ a chave já foi usada?                  mesmo comando → devolve o resultado anterior
   │                                        outro comando → 409
   ↓ escrita geral e desta ação ligadas?    não → 403
   ↓ aprovação de outra pessoa, para este
     comando exato, válida e não usada?     não → 403
   ↓ ETag ainda vale no SAP?                não → 412
executa uma vez → audita
   └─ sem resposta → 504, resultado incerto; só a reconciliação resolve
```

A chave e a aprovação são consumidas na mesma transação. Detalhes em [ADR-002](docs/adr/002-idempotencia.md) e no [modelo de segurança](docs/security.md).

### Regras de negócio

**Documentos SAP** (`POST /runs/{o2c,p2p,fi}`)

| Regra | Processo | Severidade | Dispara quando |
|---|---|---|---|
| `SD001` | O2C | MEDIUM | Pedido de venda sem fatura |
| `SD002` | O2C | HIGH / CRITICAL | Fatura sem lançamento contábil e não cancelada |
| `SD004` | O2C | HIGH | Valor da fatura diferente do pedido |
| `SD005` | O2C | HIGH | Moeda da fatura diferente do pedido |
| `CROSS004` | O2C | HIGH | Fatura aponta para pedido inexistente |
| `MM003` | P2P | HIGH | Nota de fornecedor sem pedido de compra |
| `MM004` | P2P | HIGH | Nota bloqueada há 3 dias ou mais |
| `MM005` | P2P | HIGH / CRITICAL | Preço da nota acima da tolerância, 2% por padrão |
| `MM007` | P2P | CRITICAL | Nota duplicada: mesmo fornecedor, valor, moeda e data |
| `FI001` | FI | CRITICAL | Lançamento contábil duplicado |
| `FI002` | FI | HIGH | Lançamento acima do limite, R$ 100.000 por padrão |

**Operação das concessionárias** (SQL sobre os dados do FlowGuard)

| Regra | Severidade | Dispara quando |
|---|---|---|
| `DO001` | HIGH | Entrega concluída há mais de 5 dias sem fatura |
| `DO002` | CRITICAL | Fatura sem documento contábil há mais de 1 dia |
| `DO003` | MEDIUM | Entrega aberta depois da data prevista |
| `DO004` | MEDIUM | Pedido parado por falta de estoque |
| `DO005` | HIGH | Quantidade entregue diferente da pedida |
| `DO006` | CRITICAL | Mesma referência de fatura usada mais de uma vez |

Detectar de novo não duplica a exceção. Quando o problema some dos dados, ela é encerrada.

---

### SAP simulado: cenários e falhas

O [`mock_sap/`](mock_sap) reproduz paginação OData V2 (`d.results`/`__next`) e V4 (`value`/`@odata.nextLink`), token CSRF e ETag com `If-Match`. Treze cenários trocam em execução (`POST /mock/scenario/{nome}`):

`normal` · `blocked_invoice` · `duplicate_invoice` · `billing_without_fi` · `po_price_variance` · `quantity_variance` · `late_billing` · `duplicate_journal` · `cross_module_reference_break` · `api_timeout` · `odata_pagination` · `csrf_failure` · `etag_conflict`

Falhas avulsas são programadas em `POST /mock/faults`: código HTTP, quantidade de chamadas, atraso, `Retry-After` e a opção de gravar o efeito e perder só a resposta. Os cabeçalhos `x-mock-error` e `x-mock-latency-ms` afetam uma chamada.

---

## 🧠 Verificação / Modelagem

| Camada | O que prova | Resultado |
|---|---|---|
| Unidade (Python) | Cliente OData, circuito, papéis, mascaramento, regras | 83 testes |
| Escrita protegida, em PostgreSQL | Concorrência, repetição, quatro mãos, resposta perdida, auditoria | 20 testes |
| DealerOps, em PostgreSQL | Ciclo do pedido, isolamento, fila, detecção, indicadores | 50 testes |
| Consumidor SQS, em PostgreSQL | Lote parcial e entrega repetida | 4 testes |
| Portal, unidade | Formatação e cálculo | 5 testes |
| Portal, ponta a ponta | Fluxos no navegador contra a stack completa | 9 testes |
| Terraform | Coerência da infraestrutura com provedor simulado | 3 testes, fora dos 171 |
| Carga | Limites definidos antes da medição | Aprovado |
| Ensaios de falha | SAP fora, worker morto, banco parado | 3 de 3 aprovados |

**Gabarito independente.** O gerador de dados planta 128 problemas de seis tipos e grava a lista em [`scenarios_ground_truth.json`](demo/scenarios_ground_truth.json). As regras não leem esse arquivo. O teste compara os dois conjuntos: nenhum caso perdido e nenhum a mais. Isso prova que as regras cumprem a própria definição em dados sintéticos; não mede desempenho em dados reais.

**Indicadores conferidos.** Os números da visão geral são recalculados em Python, linha a linha, e comparados com o SQL.

---

## 🧪 Desenvolvimento Experimental

```text
reproduzir o defeito → corrigir → testar com concorrência real → subir a stack → derrubar partes dela → registrar
```

### Achados reais, não plantados

**O circuito que não abria.** Cada escrita é precedida por uma leitura que busca o token CSRF. A leitura dava certo e zerava a contagem de falhas, então o circuito nunca abria. A primeira correção, por taxa de erro em 60 segundos, passou nos testes e falhou no ensaio: com tráfego saudável antes da queda, levou 29,2 s para abrir, e 3 de 6 pedidos foram para a fila morta. A versão final conta as últimas 10 chamadas e abriu em 1,8 s. As condições de tráfego dos dois ensaios não foram iguais, então isso mostra que o defeito sumiu, não um ganho percentual. [RCA-001](docs/rca/RCA-001-circuito-que-nao-abria.md)

**O painel mostrava o circuito errado.** A API exibia o estado do próprio processo, sempre fechado, enquanto o circuito aberto estava no worker. Agora cada worker publica seu estado no banco, e a API também informa quantos estão vivos.

**O curinga escondido.** Um teste procurava incidentes com `SAP_503` usando `LIKE`, e nesse operador o sublinhado casa com qualquer caractere: a busca podia trazer outro incidente. Agora o sublinhado é tratado como texto.

**Métrica lida depois de fechar a sessão.** Ao reler o código para escrever esta documentação, apareceu uma consulta em `/metrics` feita fora da transação e repetida quatro vezes por leitura. Corrigida.

---

## 🛠️ Tecnologias

- **Linguagens:** Python 3.10 e 3.12, TypeScript, SQL
- **API:** FastAPI, Pydantic, PyJWT, httpx, Prometheus client
- **Dados:** PostgreSQL 16, SQLAlchemy 2, Alembic
- **Portal:** React, Vite, gráficos em SVG próprio, sem biblioteca de gráficos
- **Integração:** OData V2 e V4, SQS opcional, n8n opcional
- **Infraestrutura:** Docker Compose, Terraform validado sem conta
- **Qualidade:** pytest, Vitest, Playwright, k6, Ruff, pip-audit, GitHub Actions

---

## 📊 Resultados

Medidos em 2026-12-28, numa máquina local, com a stack em contêineres, SAP simulado e dados sintéticos.

### Qualidade

| Medida | Valor | Origem |
|---|---|---|
| Testes | 171, nenhuma falha | [`quality.json`](docs/evidence/quality.json) |
| Cobertura de linhas | 90,4% | idem, só testes Python |
| Cobertura de ramos | 78,3% | idem |
| `security.py` / `sanitize.py` / `services.py` | 98,0% / 95,5% / 93,3% | idem; a meta era 100% e não foi atingida |

### Carga

40 segundos, 1.565 requisições, 39,1 por segundo, nenhuma falha. O limite de requisições por minuto foi elevado para o ensaio.

| Cenário | Mediana | p95 | Limite definido antes |
|---|---|---|---|
| Listar pedidos | 8,9 ms | 19,3 ms | 500 ms |
| Visão geral | 27,8 ms | 33,3 ms | 1.000 ms |
| Criar e confirmar pedido | 59,5 ms | 95,3 ms | 1.000 ms |

É um ensaio curto e local. Não indica capacidade em produção.

### Ensaios de falha

| Ensaio | Resultado medido |
|---|---|
| SAP responde 503 | Circuito abre em 1,8 s; depois da volta, os 6 pedidos concluem sem ação humana aos 36,0 s; um documento por pedido |
| Worker morto depois de o SAP gravar | O SAP recebeu 1 requisição; pedido concluído aos 11,6 s com lease de 10 s |
| PostgreSQL parado | API indica que não está pronta, volta sem reinício e a auditoria segue íntegra |

Linha do tempo completa em [`failure_drills.json`](docs/evidence/failure_drills.json).

### Dados sintéticos

18 concessionárias, 450 clientes, 164 produtos, 1.600 pedidos, 1.462 entregas, 1.332 faturas e 2.890 jobs. A mesma semente gera sempre os mesmos dados, com hash por tabela em [`seed_manifest.json`](demo/seed_manifest.json).

---

## 🖼️ Evidências

<p align="center">
  <a href="docs/assets/portal-overview.png"><img src="docs/assets/portal-overview.png" width="820" alt="Visão geral com pedidos, valor em risco e funil"></a><br>
  <sub>Visão geral da rede, com dados sintéticos. O pico de pedidos no último dia vem do ensaio de carga; o de incidentes, da primeira detecção</sub>
</p>

| | |
|:-:|:-:|
| <a href="docs/assets/portal-order.png"><img src="docs/assets/portal-order.png" width="400" alt="Detalhe de um pedido"></a><br><sub>Pedido e linha do tempo</sub> | <a href="docs/assets/portal-integrations.png"><img src="docs/assets/portal-integrations.png" width="400" alt="Integrações ERP"></a><br><sub>Integrações, circuito e fila</sub> |
| <a href="docs/assets/portal-incidents.png"><img src="docs/assets/portal-incidents.png" width="400" alt="Incidentes"></a><br><sub>Incidentes e causa raiz</sub> | <a href="docs/assets/portal-quality.png"><img src="docs/assets/portal-quality.png" width="400" alt="Qualidade e entrega"></a><br><sub>O que foi testado, em qual commit</sub> |
| <a href="docs/assets/portal-orders.png"><img src="docs/assets/portal-orders.png" width="400" alt="Lista de pedidos"></a><br><sub>Pedidos com filtro e exportação</sub> | <a href="docs/assets/portal-executive.png"><img src="docs/assets/portal-executive.png" width="400" alt="Visão executiva"></a><br><sub>Comparação entre concessionárias</sub> |
| <a href="docs/assets/portal-dark.png"><img src="docs/assets/portal-dark.png" width="400" alt="Tema escuro"></a><br><sub>Tema escuro</sub> | <a href="docs/assets/portal-mobile.png"><img src="docs/assets/portal-mobile.png" width="200" alt="Tela estreita"></a><br><sub>Tela estreita</sub> |

---

## 🚀 Aplicações

- Conciliação contínua entre vendas, entregas e contabilidade
- Fila de aprovação para correções sensíveis no ERP
- Camada de integração tolerante a falhas entre um portal e o SAP
- Referência de estudo para outbox, idempotência e isolamento por cliente

---

## 🔭 Visão de Longo Prazo

```mermaid
flowchart TB
    subgraph R1[" "]
        direction LR
        r10["v0.1 — regras sobre SAP simulado"] --> r11["v0.2 — escrita segura, operação e portal (AQUI)"] --> r12["Leitura contínua na sandbox pública"]
    end
    subgraph R2[" "]
        direction LR
        r20["Testes de contrato por API do SAP"] --> r21["Escrita controlada em homologação de um cliente"]
    end
    R1 --> R2
    style R1 fill:none,stroke:none
    style R2 fill:none,stroke:none
```

---

## 🗺️ Roadmap

- **F0 — Auditoria da v0.1** ✅ Concluída: defeitos reproduzidos por script
- **F1 — Escrita segura e identidade** ✅ Concluída: 20 testes de escrita em PostgreSQL
- **F2 — Domínio e integração assíncrona** ✅ Concluída: 50 testes em PostgreSQL
- **F3 — Portal, incidentes e assistente** ✅ Concluída: 9 testes no navegador
- **F4 — Carga e ensaios de falha** ✅ Concluída: relatórios em `docs/evidence`
- **F5 — Observabilidade** 🟡 Parcial: métricas prontas, sem rastreamento distribuído nem painel de alertas
- **F6 — Fila na AWS** 🟡 Parcial: código e Terraform testados sem conta
- **F7 — SAP Sandbox e n8n reais** ⏳ Planejada: dependem de chave e instância
- **F8 — SAP real** ⏳ Planejada: depende de contrato de comunicação

Detalhes em [ROADMAP.md](ROADMAP.md).

---

## 🕓 Histórico e Mudanças

| Versão | Data | O que mudou |
|---|---|---|
| v0.2.0 | 2026-12-28 | Escrita protegida refeita, identidade, DealerOps, worker, portal, ensaios de falha |
| v0.1.0 | 2026-10-03 | Monitores O2C, P2P e FI, SAP simulado, painel, workflows n8n e notebook |

[CHANGELOG](CHANGELOG.md) · [Migração da API v0.1](docs/api-v01-migration.md)

---

## 🔮 Próximos Passos

**Técnicos**
- Responder 503 em vez de 500 quando o banco está fora
- OpenTelemetry da API ao worker
- Limpeza automática de jobs e chaves antigas
- Row-Level Security como segunda barreira entre concessionárias
- Testar os ramos críticos que faltam

**Dependem de terceiros**
- Chave do SAP Business Accelerator Hub, instância n8n, provedor de identidade e conta AWS

---

## ▶️ Como rodar localmente

### Stack completa

Pede só Docker com Compose. A primeira subida constrói a imagem.

```bash
git clone https://github.com/Yuri-Fernando/SAP-FlowGuard.git
cd SAP-FlowGuard
docker compose up --build -d --wait flowguard-api worker
```

| O quê | Endereço |
|---|---|
| Portal | <http://localhost:8000/portal/> |
| API, documentação interativa | <http://localhost:8000/docs> |
| SAP simulado | <http://localhost:8080/docs> |
| Métricas | <http://localhost:8000/metrics> |
| Painel da v0.1, opcional | <http://localhost:8501>, com `docker compose up -d flowguard-dashboard` |
| n8n, opcional | <http://localhost:5678>, com `docker compose up -d n8n` |

A tela de entrada lista identidades de teste, sem senha:

| Identidade | Papel | Vê |
|---|---|---|
| `admin` | ADMIN | Todas as concessionárias |
| `auditoria` | AUDITOR | Todas, com auditoria |
| `operador.d001` | OPERATOR | D001 |
| `gerencia.d001` | REVIEWER | D001; decide aprovações |
| `operador.d002` | OPERATOR | D002 |
| `consulta.d002` | VIEWER | D002, só leitura |

Porta ocupada? Defina `API_PORT`, `POSTGRES_PORT`, `REDIS_PORT` ou `SAP_MOCK_PORT`. Para encerrar e apagar os dados: `docker compose down -v`.

Um passo a passo de demonstração, com queda do SAP e escrita aprovada, está no [roteiro](docs/demo-guide.md).

### Testes

```bash
python -m pip install -e ".[dev]"
docker run -d --name fg-test -e POSTGRES_PASSWORD=test -p 55439:5432 postgres:16-alpine
export TEST_DATABASE_URL=postgresql+psycopg://postgres:test@127.0.0.1:55439/postgres
python -m pytest                 # sem TEST_DATABASE_URL, os de integração são pulados
python -m ruff check .
```

No PowerShell, troque `export` por `$env:TEST_DATABASE_URL = "..."`.

```bash
cd apps/dealer-web
npm ci
npm run typecheck && npm test && npm run build
npm run e2e                      # com a stack no ar
```

### Ligar a escrita simulada

A escrita vem desligada. Para experimentar contra o SAP simulado, copie `.env.example` para `.env` e ligue `ENABLE_SAP_WRITE` e a flag da ação: `ALLOW_FI_POSTING`, `ALLOW_BILLING_CANCEL` ou `ALLOW_INVOICE_RELEASE`. A aprovação de outra pessoa continua obrigatória.

---

## 📁 Estrutura do repositório

```text
SAP-FlowGuard/
├── apps/
│   ├── api/                   # API FastAPI: rotas, limites, métricas e erros
│   ├── dealer-web/            # portal React, testes de unidade e ponta a ponta
│   └── dashboard/             # painel da v0.1 e monitor do n8n
├── src/flowguard/
│   ├── dealerops/             # pedidos, worker, incidentes, assistente, dados sintéticos
│   ├── providers/             # cliente OData, circuito e modos SAP
│   ├── rules/                 # regras O2C, P2P e FI
│   ├── services.py            # aprovação e escrita protegida
│   └── security.py            # token, papéis e escopo por concessionária
├── migrations/                # esquema versionado, adota bancos da v0.1
├── mock_sap/                  # SAP simulado com cenários e injeção de falhas
├── demo/                      # manifesto da carga e gabarito dos problemas plantados
├── infrastructure/aws/        # Terraform da fila, nunca aplicado
├── n8n/                       # workflows inativos e modelo de credenciais, sem valores
├── sql/postgres/              # criação do schema flowguard
├── scripts/                   # relatórios, ensaios de falha e validações
├── tests/                     # unidade, integração e carga
├── docs/                      # ADRs, RCAs, runbooks, contrato OpenAPI e evidências
├── output/jupyter-notebook/   # notebook de ponta a ponta da v0.1
├── .github/workflows/         # CI
├── SAP_FlowGuard_Definicao_Completa_Programa_2026-10-02.txt  # definição técnica da v0.1
└── docker-compose*.yml · Dockerfile · Makefile · pyproject.toml · ruff.toml · LICENSE
```

Não versionado (ver [`.gitignore`](.gitignore)): `.env`, `node_modules`, o build do portal, bancos locais, volumes do Docker e caches.

---

## 📚 Documentação

| Documento | Conteúdo |
|---|---|
| [Arquitetura](docs/architecture.md) | Componentes e caminhos de um pedido e de uma escrita |
| [Decisões](docs/adr/README.md) | Nove ADRs com alternativas descartadas |
| [Segurança](docs/security.md) | Papéis, ameaças, controles e limites |
| [Dicionário de dados](docs/data-dictionary.md) | Tabelas, garantias do banco e cálculo dos indicadores |
| [Situação real](docs/audit/as_built.md) | O que foi executado e o que não foi |
| [Causa raiz](docs/rca) | Três relatos com linha do tempo |
| [Runbooks](docs/runbooks) | Oito procedimentos de resposta |
| [Níveis de serviço](docs/slo.md) | Metas, medições e alertas sugeridos |
| [Roteiro de demonstração](docs/demo-guide.md) | Passo a passo |
| [Contrato da API](docs/openapi/flowguard-v1.json) | OpenAPI, conferido por teste |
| [Migração da v0.1](docs/api-v01-migration.md) | O que mudou para quem usava a API antiga |
| [Monitor do n8n](docs/n8n-monitor.md) | Níveis de monitoramento do painel antigo |
| [AWS](infrastructure/aws/README.md) | Fila e consumidor opcionais |

---

## ⚠️ Limitações

- **Sem SAP real.** O simulado reproduz o protocolo e as falhas que interessam, mas não prova como um tenant responde. O efeito único depende de o SAP permitir consultar um comando pelo identificador do cliente, o que varia por API.
- **Sem operação contínua.** As medições são de ensaios curtos numa máquina local.
- **Sem alta disponibilidade.** Um PostgreSQL, sem réplica. Se ele cai, tudo para.
- **Limite de requisições por processo.** Com várias réplicas, precisa ir para o gateway.
- **Auditoria detecta alteração, não impede.** Quem administra o banco pode reescrever a cadeia inteira.
- **Provedor de identidade externo não testado.** A validação usa chaves geradas nos testes.
- **Redis sem uso.** Continua no Compose por herança da v0.1.
- **Notebook e painel da v0.1** foram mantidos, não ampliados.

---

## Status

🟡 **MVP técnico funcional, v0.2.0.** Validado localmente com SAP simulado: 171 testes, carga e três ensaios de falha. Escrita em SAP real desligada; nuvem, sandbox com chave e n8n ainda não executados.

---

## Contexto / Observações

Peça de portfólio, sem afiliação com a SAP ou com qualquer fabricante ou rede de concessionárias. Nomes de produtos e marcas da SAP pertencem à SAP. Todas as concessionárias, clientes, pedidos e valores são gerados por script. O repositório não concede acesso nem licença a sistemas SAP.

---

## 🔗 Projetos Relacionados

| Projeto | Relação |
|---|---|
| [RealTime-ML-Inference-Lab](https://github.com/Yuri-Fernando/RealTime-ML-Inference-Lab) | Mesma preocupação com falha, carga e evidência, aplicada a inferência de modelos |
| [ThemisAI](https://github.com/Yuri-Fernando/ThemisAI) | governança e trilha de auditoria aplicadas a IA; mesma filosofia de decisão auditável |
| [IFRS17_Risk](https://github.com/Yuri-Fernando/IFRS17_Risk) | outro projeto do portfólio no domínio financeiro/contábil |

---

## 🤖 Autor

**Yuri Fernando Dubbern**

Engenharia Elétrica · Ciência da Computação · Inteligência Artificial ·
Sistemas Embarcados · Projeto de Hardware · Pesquisa e Desenvolvimento

[LinkedIn](https://www.linkedin.com/in/yuridubbern) · [GitHub](https://github.com/Yuri-Fernando) · [Lattes](http://lattes.cnpq.br/7151392692642166) · [Linktree](https://linktr.ee/yuri.f.dubbern)

## Licença

MIT — ver [LICENSE](LICENSE).
