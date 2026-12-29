# Plano de teste: SAP Sandbox e SAP real

**Estado: NOT_RUN.** Nada abaixo foi executado contra um SAP. O modo `live` continua desligado no código: [`factory.py`](../../src/flowguard/providers/factory.py) se recusa a construí-lo.

O plano tem três etapas, e cada uma só começa quando a anterior passa.

| Etapa | O que prova | O que exige | Escreve no SAP? |
|---|---|---|---|
| 1. Sandbox pública | Os campos e formatos que lemos existem num S/4HANA | Uma chave gratuita da SAP | Não |
| 2. Tenant de teste, leitura | Autenticação, volume e permissões reais | Tenant de homologação e contrato de comunicação | Não |
| 3. Tenant de teste, escrita | ETag, CSRF, resposta perdida e reconciliação | Etapa 2, usuário técnico de escrita e aprovação de quem responde pelo tenant | Sim, só em homologação |

Produção está fora deste plano.

## Etapa 1: sandbox pública

### Preparar
1. Entrar em [api.sap.com](https://api.sap.com) com uma conta SAP e abrir uma API do S/4HANA Cloud, por exemplo *Sales Order (A2X)*.
2. Usar **Show API Key** e copiar a chave.
3. Definir a chave só na sessão do terminal. Não gravar em arquivo versionado nem passar como argumento.

```powershell
$env:SAP_API_KEY = Read-Host "Chave" -MaskInput     # PowerShell 7
$env:PYTHONPATH = "src"
python scripts/sap_contract_check.py --sandbox
```

```bash
read -rs SAP_API_KEY && export SAP_API_KEY
PYTHONPATH=src python scripts/sap_contract_check.py --sandbox
```

O script só faz GET, quatro no total, e grava `docs/evidence/sap_contract_sandbox.json` com nomes de campo e contagens. Nenhum valor de documento vai para o relatório.

### Ler o resultado

| Estado | Significado | O que fazer |
|---|---|---|
| `OK` | Todos os campos usados pelas regras existem | Seguir |
| `MISSING_FIELDS` | Falta campo; o relatório diz qual regra quebra | Corrigir o mapeador antes de seguir |
| `EMPTY` | A API respondeu sem linhas | Inconclusivo: tentar com `--top 200` |
| `REFUSED` | 401 ou 403 | Conferir a chave e se a API está liberada para ela |
| `UNREACHABLE` | Rede, 404 ou 5xx | Conferir o caminho na página da API |
| `UNEXPECTED_FORMAT` | A resposta não é OData V2 nem V4 | Abrir a resposta à mão e revisar o cliente |

### Hipóteses que esta etapa deve derrubar ou confirmar

O SAP simulado foi escrito por nós. Se ele e os mapeadores tiverem o mesmo engano, os testes passam mesmo assim. Estes são os pontos em que isso é mais provável:

| # | Hipótese a verificar | Se for verdade | Correção prevista |
|---|---|---|---|
| H1 | `A_BillingDocument` não traz `SalesDocument` no cabeçalho, só no item | SD001 e CROSS004 dariam falso positivo | Ler `A_BillingDocumentItem` ou usar `$expand=to_Item` |
| H2 | `PurchaseOrder` (V4) não traz `PurchaseOrderNetAmount` | MM005 acusaria toda nota, porque o valor do pedido viraria zero | Somar os itens; sem valor, a regra não deve opinar |
| H3 | `A_SupplierInvoice` não traz `PurchaseOrder` no cabeçalho | MM003 diria que toda nota está sem pedido | Ler a referência em `A_SuplrInvcItemPurOrdRef` |
| H4 | `CancelledBillingDocument` vem vazio na fatura original e preenchido na de estorno | SD002 poderia tratar errado o par | Teste com um par real de original e estorno |
| H5 | Nem toda API devolve ETag na leitura da coleção | A escrita da etapa 3 precisa de uma leitura individual antes | Ler a entidade pela chave antes de pedir aprovação |
| H6 | A sandbox limita chamadas por minuto | O monitor receberia 429 | Já tratado: `Retry-After` é respeitado; medir o limite |

Enquanto H1 a H3 estiverem em aberto, os achados das regras em modo `sandbox` ou `hybrid` **não devem ser lidos como problemas reais**.

### Depois do contrato

1. `SAP_MODE=sandbox` e um ciclo de cada monitor (`o2c`, `p2p`). O `fi` devolve vazio, porque não há API de lançamentos ligada neste modo.
2. Conferir à mão cinco exceções contra o documento na página da API.
3. `SAP_MODE=hybrid`: a escrita tem de continuar indo ao simulado e sair marcada como simulada.
4. Trocar a chave por uma inválida: a API deve responder erro do SAP sem mostrar a chave na resposta nem no log.

### Aceite da etapa 1
- [ ] Relatório de contrato com `status: PASS`, gerado no commit que será publicado.
- [ ] H1 a H6 respondidas neste arquivo, cada uma com a data.
- [ ] Um teste de regressão, com a forma real da resposta e valores inventados, para cada correção.
- [ ] O SAP simulado passa a responder na mesma forma.
- [ ] Cinco exceções conferidas à mão, sem falso positivo.
- [ ] Busca pela chave no log, no trace e no repositório: nenhuma ocorrência.

## Etapa 2: leitura num tenant de homologação

### O que pedir a quem administra o tenant

| Item | Detalhe |
|---|---|
| Ambiente | Homologação, com dados que possam ser vistos pela equipe |
| Usuário técnico de leitura | Só para este sistema, sem acesso de diálogo |
| Contrato de comunicação | Um cenário por API: pedido de venda, faturamento, pedido de compra, fatura de fornecedor |
| Escopo organizacional | Lista de organizações de venda e empresas permitidas |
| Autenticação | OAuth 2.0 ou certificado, se disponível; Basic só com HTTPS e senha em cofre |
| Rede | Endereços de saída liberados e limite de chamadas combinado |
| Contato | Quem avisar, e quem pode cortar o acesso, durante o teste |

### O que falta no código
1. Um `SapLiveProvider` só de leitura, com os caminhos do tenant em configuração.
2. Ligação por duas chaves: `SAP_MODE=live` e uma confirmação explícita do ambiente. Uma só não basta.
3. Recusa ao subir se o usuário de leitura e o de escrita forem o mesmo.
4. Leitura incremental por data de alteração. Hoje cada ciclo lê a coleção, com teto de 20 mil itens.
5. Mapa de organização de vendas para concessionária, sem o qual o isolamento por concessionária não vale para dados do SAP.

### Testes

| Teste | Esperado |
|---|---|
| Verificador de contrato com o endereço do tenant (`--base-url`) | `PASS`; o verificador já exige HTTPS fora da máquina local |
| Credencial errada | 401 tratado, circuito fechado, sem senha no log |
| Usuário sem autorização numa API | Só aquele monitor falha |
| Coleção maior que uma página | Mesma contagem que a transação equivalente no SAP |
| Virada de dia no fuso do tenant | Data do documento igual à do SAP |
| Uma hora no ritmo combinado | Sem 429 sustentado e sem queixa de quem administra o tenant |

### Aceite da etapa 2
- [ ] Contagens conferidas com o SAP em três períodos diferentes.
- [ ] Taxa de falso positivo por regra medida numa amostra revisada por quem conhece o processo.
- [ ] Nenhum dado pessoal gravado além do que o [dicionário de dados](../data-dictionary.md) prevê.
- [ ] Prazo de retenção combinado e aplicado ([RB-009](../runbooks/RB-009-retencao.md)).

## Etapa 3: escrita num tenant de homologação

Começar pela ação mais fácil de desfazer e parar em cada uma até ela passar.

| Ordem | Ação | Por que nesta ordem | Como desfazer |
|---|---|---|---|
| 1 | Liberar fatura de fornecedor bloqueada | Não cria documento | Bloquear de novo |
| 2 | Estornar documento de faturamento | Cria um estorno, rastreável | Não se desfaz: usar só faturas criadas para o teste |
| 3 | Lançar documento contábil | Maior efeito | Estorno contábil |

### Travas que continuam valendo
Todas já existem e são testadas com o simulado:
- `ENABLE_SAP_WRITE` e a chave da ação começam em `false`.
- Aprovação por outra pessoa, presa ao hash do comando e com validade.
- ETag específico obrigatório; `*` é recusado.
- Escrita nunca é repetida às cegas. Resposta perdida vira `UNKNOWN` e exige consulta.

### O que o simulado não consegue provar
1. **Reconciliação.** O simulado guarda o `command_id` e responde se ele foi aplicado. Um SAP real não conhece esse identificador. Para cada API é preciso achar um campo de referência que aceite o nosso id e possa ser consultado depois. **Sem esse campo, a ação não deve ser ligada.**
2. **Token CSRF** ligado à sessão e aos cookies, que o simulado não exige.
3. **Bloqueio por outro usuário** com o documento aberto.
4. **Período contábil fechado** e outras validações de negócio que respondem 400 com mensagem própria.
5. **Efeitos em cadeia**, como o estorno de fatura que gera documento contábil.

### Testes

| Teste | Esperado |
|---|---|
| Caminho feliz, uma vez por ação | Um documento no SAP, auditoria com os dois lados |
| Mesma chave de idempotência duas vezes | Um documento |
| ETag vencido (alterar o documento antes) | 412, nada gravado |
| Derrubar a rede depois de enviar | `UNKNOWN`; a reconciliação acha o documento sem criar outro |
| Usuário de escrita sem autorização | 403 tratado, comando em `FAILED` |
| Documento aberto por outro usuário | Falha definida, sem nova tentativa automática |
| Desligar `ENABLE_SAP_WRITE` no meio | O comando seguinte é recusado |

### Aceite da etapa 3
- [ ] Os sete testes passam para cada ação ligada, com o número do documento anotado fora do repositório.
- [ ] Nenhum documento duplicado, conferido no SAP e não só no FlowGuard.
- [ ] Desligamento de emergência ensaiado: da decisão até a primeira recusa, com o tempo medido.
- [ ] Quem responde pelo tenant assina o resultado.

## Voltar atrás

| Situação | Ação |
|---|---|
| Achados errados em sandbox ou hybrid | `SAP_MODE=mock` e reiniciar a API e o worker |
| Escrita inesperada | `ENABLE_SAP_WRITE=false`; pedir a suspensão do usuário de escrita; seguir o [RB-008](../runbooks/RB-008-acesso-indevido.md) |
| Chave ou senha exposta | Revogar na origem primeiro, investigar depois |

## Registro

| Data | Etapa | Commit | Resultado | Evidência |
|---|---|---|---|---|
| — | — | — | NOT_RUN | — |
