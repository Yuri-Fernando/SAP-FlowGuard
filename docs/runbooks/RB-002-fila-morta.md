# RB-002 · Mensagens na fila morta (DLQ maior que zero)

**Sinais.** Incidente crítico `Integração SAP com falha`; jobs em `DEAD`; `flowguard_jobs{status="DEAD"}` maior que zero.

**Impacto.** O pedido existe no FlowGuard e não chegou ao SAP. Ninguém vai tentar de novo sem uma pessoa.

## Diagnóstico
1. Integrações ERP → Fila de integração → estado Fila morta. Anote `last_error_code` e `correlation_id`.
2. Classifique:
   - `SAP_REJECTED` ou `SAP_4xx`: o conteúdo ou a permissão está errado. Reenviar igual falha igual.
   - `SAP_503`, `SAP_NETWORK`: as tentativas acabaram durante a queda. Reenviar resolve depois que o SAP voltar.
   - `SAP_UNKNOWN`: o resultado ainda é incerto. O reenvio consulta o SAP antes de escrever.
3. Abra o pedido e confira a linha do tempo.

## Mitigação
1. Corrija a causa primeiro.
2. Com papel de administração, informe o motivo e use Reenviar. O motivo vai para a auditoria.
3. Reenvie um job, confira o resultado e só depois os outros.

## Verificação
O job termina em `SUCCEEDED`. O `event_id` é o mesmo do envio original, então o SAP reconhece a repetição e não cria outro documento.
