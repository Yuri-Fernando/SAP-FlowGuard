# RB-001 · SAP indisponível, lento ou limitando chamadas (503, 429, timeout)

**Sinais.** Incidente `Integração SAP com falha: SAP_503`, `SAP_429` ou `SAP_NETWORK`; `flowguard_sap_circuit_open` em 1; fila crescendo na visão Integrações ERP.

**Impacto.** Pedidos continuam sendo confirmados, alocados e expedidos. O envio ao SAP atrasa. Nada é marcado como sincronizado antes da confirmação do SAP.

## Diagnóstico
1. Em Integrações ERP, veja o circuito, as respostas HTTP e o p95 da janela.
2. Separe os casos: 503 e timeout são do SAP ou da rede; 429 é volume nosso; 401 e 403 são credencial, e o worker não insiste neles.
3. Veja o `last_error_code` dos jobs em `RETRY`. `SAP_CIRCUIT_OPEN` quer dizer que o SAP nem foi chamado, e essa tentativa não conta.
4. Um job em `UNKNOWN` recebeu timeout depois do envio. Não reenvie à mão: o worker consulta o SAP pelo `command_id` antes de tentar de novo.

## Mitigação
- 503 ou rede: espere. O circuito abre, testa sozinho e fecha quando o SAP volta.
- 429: o worker respeita o `Retry-After`. Se persistir, pare um dos workers.
- Janela longa: `docker compose stop worker`. Os eventos ficam no outbox. Volte com `docker compose start worker`.

## Verificação
- Circuito fechado, fila em zero, nenhum job novo na fila morta.
- Um pedido afetado tem um único documento SAP.

## Encerramento
A volta do SAP registra `RECOVERED` no incidente, mas não o encerra. Reconheça, registre causa raiz e prevenção e só então resolva.
