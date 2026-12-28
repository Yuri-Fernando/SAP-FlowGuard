# RB-008 · Falha de autenticação ou acesso a dados de outra concessionária

**Sinais.** Aumento de 401 ou 403; alguém relata ver pedido que não é da sua concessionária; `DEMO_AUTH` ligado fora de ambiente local.

**Impacto.** Tratar como crítico até provar o contrário.

## Contenção
1. Havendo indício de vazamento entre concessionárias, tire a API do ar. Indisponibilidade é melhor que exposição.
2. Para uma pessoa específica, desative o usuário no banco. O papel é lido a cada requisição, então o efeito é imediato, mesmo com o token ainda válido.
3. Com chave de assinatura comprometida, troque-a no provedor de identidade. O JWKS novo invalida os tokens antigos.

## Diagnóstico
1. Filtre a auditoria por `actor` e por `correlation_id`.
2. Reproduza com duas identidades de demonstração: `operador.d001` pedindo um recurso da D002 deve receber 404, e não 403, para não confirmar que o recurso existe.
3. Confira se o papel não foi concedido sem `dealer_id`: papel global enxerga tudo.

## Correção e verificação
1. Escreva o teste que reproduz o acesso indevido antes de corrigir.
2. `pytest tests/integration/test_dealerops.py -k "dealer or tenant"` passa, incluindo a exportação CSV e os indicadores.
3. Registre causa raiz, período, concessionárias afetadas e quem foi avisado.
