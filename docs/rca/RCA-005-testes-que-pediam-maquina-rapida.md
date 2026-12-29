# RCA-005 · Testes que só passavam em máquina rápida

| | |
|---|---|
| Origem | Medição final da 0.3.0, em 2026-12-29 |
| Severidade | Baixa: o produto se comportou como deveria |
| Responsável | Manutenção do projeto |
| Estado | Testes corrigidos; medição passou para um runner limpo |

## O que aconteceu
Numa máquina com a CPU em 100% por outros programas, as suítes levaram 25 minutos. Dois de 229 testes falharam, e o teste de carga reprovou em quatro limites:

| Cenário | p95 medido | Limite |
|---|---|---|
| Listar pedidos | 8.205,9 ms | 500 ms |
| Visão geral | 13.960,8 ms | 1.000 ms |
| Criar e confirmar pedido | 14.996,8 ms | 1.000 ms |

O QualityFabric recebeu esse resultado e bloqueou a versão.

## Causa raiz dos dois testes
- **Resposta perdida.** O teste esperava ver só a primeira tentativa. A espera antes da segunda começa em 1 s. Com a máquina lenta, ela venceu dentro do próprio teste, e o job foi concluído pela consulta ao SAP, que é o comportamento certo.
- **Detectar de novo não duplica.** O relógio de negócio anda com o relógio real. Durante a execução, mais uma entrega passou da data prevista e foi detectada, também com razão.

## Correção
Os testes agora fazem uma tentativa só, e congelam o relógio de negócio entre as duas detecções. Nenhum limite e nenhuma regra do produto mudou.

## A carga
Os limites continuam os mesmos. O resultado acima mede a disputa por CPU naquela máquina, não a aplicação, e fica registrado aqui em vez de ser descartado. A CI ganhou o job `quality`, que mede num runner sem outros programas, e é de lá que vêm os números publicados.

## Prevenção
Um teste que depende de tempo deve controlar o relógio ou o número de passos.
