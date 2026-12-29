# Segurança

## Princípios
- **Recusa por padrão.** Sem provedor de identidade, todo token é recusado. Sem flag, toda escrita é recusada. `ENVIRONMENT` vale `production` quando ausente, e nesse modo os atalhos de demonstração impedem a API de subir.
- **O cliente não informa quem é nem a que concessionária pertence.** Os dois vêm do token e do banco.
- **Falha fechada.** Sem banco, nada é executado e a resposta é 503.

## Papéis

| Permissão | VIEWER | OPERATOR | REVIEWER | AUDITOR | ADMIN |
|---|:-:|:-:|:-:|:-:|:-:|
| Ler | ✓ | ✓ | ✓ | ✓ | ✓ |
| Criar e mover pedidos | | ✓ | | | ✓ |
| Pedir aprovação e executar escrita | | ✓ | | | ✓ |
| Decidir aprovação | | | ✓ | | ✓ |
| Reconhecer e resolver incidentes | | ✓ | | | ✓ |
| Ler auditoria | | | | ✓ | ✓ |
| Tirar job da fila morta | | | | | ✓ |

Nem o ADMIN decide a aprovação que ele mesmo pediu.

## Ameaças e controles

| Ameaça | Controle | Teste |
|---|---|---|
| Aprovar um comando e executar outro | Aprovação ligada ao hash do comando, com validade e uso único | `test_writeback.py` |
| Aprovar o próprio pedido | Regra das quatro mãos no serviço | `test_writeback.py` |
| Ver ou alterar dados de outra concessionária | Filtro em toda consulta, chave composta no banco, resposta 404 | `test_dealer_scope_holds_on_every_listing` |
| Rota nova que esqueça o filtro de concessionária | Row-Level Security: o banco esconde a linha | `test_isolation.py` |
| Escrever duas vezes | Reserva da chave, hash do comando, consulta antes de reenviar | `test_writeback.py`, ensaio do worker |
| Link de paginação apontando para a rede interna | Mesma origem obrigatória; redirecionamento nunca é seguido | `test_odata_client.py` |
| Token forjado | Só RS256 e ES256; emissor, audiência e validade obrigatórios | testes de unidade |
| Permissão revogada que continua valendo | Papéis lidos do banco a cada requisição | `test_roles_are_enforced_and_revocation_is_immediate` |
| Dado pessoal ou credencial em log | Lista de campos permitidos, o resto vira hash; padrões mascarados | testes de unidade |
| Fórmula maliciosa no CSV exportado | Células perigosas neutralizadas | testes de unidade |
| Alterar a auditoria | Encadeamento por hash, conferido sob demanda | `test_writeback.py` |
| Instrução escondida em texto de incidente | O assistente não interpreta texto nem alcança escrita | `test_assistant_is_read_only_and_ignores_instructions_in_the_text` |
| Corpo gigante ou rajada | Limite de 256 kB e de 600 requisições por minuto, somado entre réplicas | `test_limits_and_hostile_input`, `test_rate_limit.py` |
| Segredo gravado no repositório | gitleaks sobre todo o histórico, a cada push | job `secrets` da CI |
| Dependência ou imagem com falha conhecida | pip-audit, npm audit e Trivy; SBOM em CycloneDX | jobs `python`, `web` e `image` |
| Número de documento vazando em trace | Spans criados à mão, só com rota, código e tentativa | `observability_drill.py` |

## Limites conhecidos
- O limite de requisições é por endereço e em janela fixa: na virada do minuto, um cliente pode somar até o dobro. Sem Redis, volta a ser por processo.
- O RLS protege contra erro de programação, não contra quem tem a senha do banco. Worker, carga e migrações não passam por ele.
- A cadeia de auditoria detecta alteração, mas quem administra o banco pode reescrevê-la inteira. Retenção protegida exige um destino externo.
- `/metrics` não pede token. Os rótulos não trazem concessionária nem usuário, mas a rota deve ficar numa rede interna.
- O provedor OIDC externo não foi testado com um serviço real. Quando ele troca de chave, um token assinado com a nova pode ser recusado por até 30 s: é o intervalo mínimo entre buscas, que impede token inventado de gerar uma chamada por requisição.
- Não há TLS na stack local. Coloque um proxy na frente antes de expor.

## Antes de usar com um SAP real
- Usuários técnicos separados para leitura e escrita, com o menor privilégio possível.
- Credenciais num cofre, nunca em export de workflow ou no repositório.
- Lista de destinos de rede permitidos.
- Confirmação, por API, de que é possível consultar um comando pelo identificador do cliente.
