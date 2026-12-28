# RCA-001 · O circuito do SAP não abria a tempo

| | |
|---|---|
| Origem | Ensaio de falha local, SAP simulado, dados sintéticos |
| Severidade | Alta: pedidos esgotaram as tentativas durante uma queda curta |
| Responsável | Manutenção do projeto |
| Estado | Corrigido, com testes de regressão |

## Impacto
Numa queda simulada com 503 em todos os envios, o circuito levou 29,2 s para abrir. Nesse intervalo o worker gastou tentativas contra um SAP que não respondia, e 3 dos 6 pedidos foram para a fila morta. Nenhum pedido foi marcado como sincronizado indevidamente e nenhum documento foi duplicado.

## Linha do tempo da investigação
1. **Primeira versão: falhas seguidas.** Os testes de unidade passavam, mas na integração o circuito nunca abria. Cada POST é precedido por um GET que busca o token CSRF; o GET dava certo e zerava a contagem.
2. **Segunda versão: taxa de erro.** O circuito abria com pelo menos 50% de erro numa janela de 60 s. O teste isolado passou.
3. **Ensaio com tráfego anterior.** Com a stack recebendo pedidos saudáveis antes da queda, os sucessos antigos continuavam na janela e diluíram a taxa: abertura em 29,2 s.
4. **Terceira versão: contagem.** 5 falhas entre as últimas 10 chamadas. No ensaio final o circuito abriu em 1,8 s e os 6 pedidos foram concluídos.

## Causa
- **Imediata:** o critério de abertura dependia de quanto tráfego saudável houve no minuto anterior.
- **Raiz:** os testes exercitavam o circuito com uma sequência de falhas a partir do zero. Nenhum reproduzia as duas condições reais: a chamada preparatória antes de cada escrita e o tráfego que já existia.

## Correção
- Janela por quantidade de chamadas, não por tempo.
- A chamada de CSRF só conta quando falha, porque o sucesso dela não prova que o SAP aceita escrita.

## Prevenção
- Testes de regressão para os dois casos em `tests/unit/test_odata_client.py` e `tests/integration/test_dealerops.py`.
- O ensaio com a stack completa roda na CI ([`failure_drills.py`](../../scripts/failure_drills.py)).

## Limite da comparação
Os 29,2 s e o 1,8 s vêm de ensaios com tráfego anterior diferente. A comparação mostra que o defeito sumiu, não uma melhora percentual.
