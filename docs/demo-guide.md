# Roteiro de demonstração

Suba a stack com `docker compose up --build -d --wait flowguard-api worker` e abra <http://localhost:8000/portal/>. Escolha uma identidade de teste na tela de entrada; não há senha.

## 1. Portal, 5 minutos
1. Entre como `admin`. Em **Visão geral**, mostre pedidos, valor em risco e funil. A faixa amarela lembra que os dados são sintéticos.
2. Em **Pedidos**, abra um pedido e percorra a linha do tempo.
3. Saia e entre como `operador.d002`. A lista só traz a concessionária D002.
4. Em **Incidentes**, abra um incidente e peça a explicação. O assistente cita as evidências e o runbook, e não oferece nenhum botão de ação.
5. Em **Qualidade e entrega**, mostre o commit medido e o que foi testado.

## 2. SAP fora do ar
```bash
curl -X POST localhost:8080/mock/faults -H 'content-type: application/json' \
  -d '{"status": 503, "count": 20}'
```
Crie e confirme um pedido no portal. A confirmação funciona; em **Integrações ERP** o circuito abre e o job espera. Depois:
```bash
curl -X DELETE localhost:8080/mock/faults
```
O job conclui sozinho em cerca de meio minuto. O incidente registra a recuperação, mas só fecha com causa raiz e prevenção.

## 3. Escrita com aprovação
1. `POST localhost:8000/runs/o2c` cria a exceção `SD002`, fatura sem documento contábil.
2. Uma pessoa pede aprovação em `POST /api/v1/approvals`. Tente decidir com a mesma identidade: a resposta é 403.
3. Aprove com outra identidade e execute em `POST /api/v1/writebacks/mock`. Com as flags no padrão, a resposta é 403: a aprovação não substitui a permissão de escrita.

## 4. Nota de fornecedor acima da tolerância
1. `POST localhost:8080/mock/scenario/po_price_variance`
2. `POST localhost:8000/runs/p2p`
3. Regra `MM005`: pedido de compra de 100.000 contra nota de 107.500, com tolerância de 2%.

## 5. Ensaios automáticos
```bash
WORKER_LEASE_SECONDS=10 docker compose up --build -d --wait flowguard-api worker
python scripts/failure_drills.py
```
O script derruba o worker e o banco da stack local e grava a linha do tempo em [`evidence/failure_drills.json`](evidence/failure_drills.json).

## n8n
Os workflows em `n8n/workflows` estão inativos, sem credenciais, e só tiveram a estrutura validada. Eles nunca foram executados numa instância real.
