# Fila e consumidor na AWS (opcional)

**Nunca aplicado.** Este diretório foi validado com `fmt`, `validate` e testes com provedor simulado, sem credencial e sem custo.

## O que descreve
- Fila SQS e fila morta, com criptografia gerenciada
- Função Lambda que consome a fila com resposta parcial de lote e concorrência limitada
- Papel IAM que só lê essa fila e só escreve nos próprios logs
- Alarme quando chega mensagem na fila morta

## O que falta de propósito
Banco, rede privada, API pública e domínio, que cobram mesmo parados.

## O que falta para funcionar
- A imagem do projeto não traz o runtime da Lambda (`awslambdaric`). É preciso criar uma imagem própria para o consumidor.
- Um PostgreSQL acessível pela função.
- `database_url` hoje entra como variável de ambiente. Num uso real, leia de um cofre de segredos.

## Validar sem conta
```bash
terraform -chdir=infrastructure/aws init -backend=false
terraform -chdir=infrastructure/aws validate
terraform -chdir=infrastructure/aws test
```

`terraform apply` cria recursos cobrados. Faça só com orçamento e autorização de quem paga a conta.
