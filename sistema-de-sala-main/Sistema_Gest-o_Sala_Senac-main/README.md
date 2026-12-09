# Sistema_Gestão_Sala_Senac
Sistema de Gestão de Sala

## Configuração das notificações por e-mail

O sistema envia e-mails pelo serviço Brevo (API HTTPS). O endereço de destino pode ser Gmail, Outlook ou outro provedor; o endereço remetente precisa estar validado no Brevo.

1. Instale as dependências de `requirements.txt`.
2. Configure no ambiente (local ou Vercel): `BREVO_API_KEY`, `MAIL_DEFAULT_SENDER`, `MAIL_SENDER_NAME`, `CRON_SECRET`, além das variáveis existentes do Flask e MySQL (`FLASK_SECRET_KEY`, `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`).
3. Execute uma única vez o arquivo `migracao_notificacoes.sql` no banco de dados já utilizado pelo sistema. Ele cria somente a tabela de controle dos lembretes; não altera usuários nem reservas.
4. Faça o deploy do projeto incluindo `vercel.json`. O agendamento chama `/tarefas/enviar-lembretes` diariamente às 13:00 UTC (09:00 no fuso de Campo Grande). A rotina exige o cabeçalho `Authorization: Bearer <CRON_SECRET>`.

As operações principais são confirmadas no banco antes da tentativa de envio. Se o serviço de e-mail estiver indisponível, o sistema registra a falha no log sem desfazer o cadastro ou a reserva.
