# Configuração das notificações por e-mail

## Variáveis de ambiente

Configure na Vercel (Production e Preview, quando desejar testar em ambos):

- `BREVO_SMTP_SERVER=smtp-relay.brevo.com`
- `BREVO_SMTP_PORT=587`
- `BREVO_SMTP_LOGIN=c7751b001@smtp-brevo.com`
- `BREVO_SMTP_KEY`: chave SMTP gerada no Brevo (não coloque no Git).
- `EMAIL_FROM=mateuzl.dev02@outlook.com`
- `EMAIL_FROM_NAME=Senac Reserva`
- `REMINDER_CRON_SECRET`: segredo aleatório longo, criado por você.

A conta remetente precisa estar validada no Brevo. O endereço de envio deve ser um remetente autorizado na conta.

## Migração do banco

Antes de ativar os lembretes, execute manualmente o arquivo
`migrations/001_notificacoes_email.sql` no banco MySQL. O sistema não executa
essa alteração automaticamente. Não é necessário executar a migração para os
outros avisos transacionais (cadastro, reserva, alteração, cancelamento,
desativação e redefinição de senha).

## Agendamento do lembrete de 24 horas

Configure um serviço de cron externo para fazer uma requisição **POST a cada
15 minutos** para:

`https://SEU-DOMINIO/tarefas/lembretes-reserva`

Envie o cabeçalho HTTP:

`Authorization: Bearer SEU_REMINDER_CRON_SECRET`

O valor depois de `Bearer` deve ser exatamente o mesmo configurado em
`REMINDER_CRON_SECRET` na Vercel. Não use o segredo na URL nem o publique.

O endpoint procura reservas confirmadas cujo início esteja na janela entre
24 horas e 24 horas e 15 minutos a partir do horário do banco. Ele registra
o lembrete em `notificacao_email_reserva` para evitar reenviar quando já
constar como enviado. Falhas ficam marcadas como erro e podem ser tentadas
novamente enquanto a reserva ainda estiver na janela.

## Teste recomendado

1. Configure as variáveis no ambiente de Preview.
2. Execute a migração em um banco de testes, não no banco de produção.
3. Crie uma conta de teste e valide o e-mail de boas-vindas.
4. Faça uma reserva de teste e valide confirmação, alteração e cancelamento.
5. Teste redefinição de senha e desativação de conta com usuários de teste.
6. Para testar o lembrete, crie uma reserva aproximadamente 24 horas à frente
   e execute o endpoint pelo cron ou manualmente com o cabeçalho autorizado.

Os e-mails são enviados depois da confirmação da operação no banco. Uma falha
SMTP é registrada nos logs e não desfaz o cadastro ou a reserva.
