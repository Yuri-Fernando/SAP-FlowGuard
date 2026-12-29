# Roadmap

Estados: DONE, PARTIAL, NOT_RUN, NOT_SUPPORTED. A evidência de cada item entregue está em [`docs/audit/as_built.md`](docs/audit/as_built.md).

## Entregue

| Item | Versão | Estado |
|---|---|---|
| Escrita protegida, identidade e isolamento | 0.2.0 | DONE |
| Domínio de concessionárias, integração assíncrona e incidentes | 0.2.0 | DONE |
| Portal, carga e ensaios de falha | 0.2.0 | DONE |
| 503 quando o banco está fora | 0.3.0 | DONE |
| Row-Level Security | 0.3.0 | DONE |
| Limite de requisições entre réplicas | 0.3.0 | DONE |
| Rastreamento da API ao SAP | 0.3.0 | DONE |
| Painel e alertas entregues | 0.3.0 | DONE: o destino é um receptor local |
| Limpeza de dados operacionais | 0.3.0 | DONE: manual, sem agendamento |
| Entrega de resultados ao QualityFabric | 0.3.0 | DONE: por arquivos, sem servidor |
| Consumidor SQS e Lambda | 0.2.0 | PARTIAL: sem AWS real |

## Próximo: SAP Sandbox e SAP real

O roteiro está em [`docs/plans/sap-sandbox-e-real.md`](docs/plans/sap-sandbox-e-real.md), com hipóteses, critérios de aceite e volta atrás.

| Etapa | Estado | Falta |
|---|---|---|
| 1. Leitura no SAP Sandbox | NOT_RUN | Chave do SAP Business Accelerator Hub |
| 2. Leitura num SAP de homologação | NOT_RUN | Acesso autorizado e acordo de comunicação |
| 3. Escrita controlada em homologação | NOT_SUPPORTED | Etapas 1 e 2 aprovadas e o modo `live`, hoje desligado no código |

## Depende de terceiros

| Item | Estado | Falta |
|---|---|---|
| Provedor OIDC externo | NOT_RUN | Um provedor configurado |
| Execução dos workflows n8n | NOT_RUN | Uma instância n8n |
| Implantação na AWS | NOT_RUN | Conta, orçamento e autorização |
| Aviso de alerta a uma pessoa | NOT_RUN | Um canal e alguém de plantão |

## Ideias sem data
- Agendar a limpeza, depois de definido o prazo com quem responde pelos dados.
- Cortar a espera de mais de 10 s enquanto o banco está caindo.

## Fora do plano
- **Modelo de linguagem no assistente.** O texto atual sai de dados e regras e é sempre o mesmo para a mesma situação. Um modelo exigiria conta paga ou placa de vídeo e não mudaria a decisão, que continua com uma pessoa.
