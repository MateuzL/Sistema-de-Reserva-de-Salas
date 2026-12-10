# SENAC Reserva — versão integrada

Esta versão usa seu projeto principal como base e preserva as telas, rotas e o painel de acompanhamento originais. Foi incorporada a geração de relatórios gerenciais em PDF do segundo projeto.

## Requisitos
- Python 3.10 ou superior
- XAMPP com MySQL/MariaDB iniciado
- HeidiSQL para administrar o banco `senac_reserva`

## Instalação no Windows
1. Faça uma cópia de segurança da pasta do projeto original.
2. Abra o XAMPP e inicie MySQL. Não é necessário iniciar Apache para executar o Flask.
3. Abra um terminal nesta pasta.
4. Crie e ative um ambiente virtual (opcional, mas recomendado):
   ```powershell
   py -m venv venv
   .\venv\Scripts\Activate.ps1
   ```
5. Instale as dependências:
   ```powershell
   pip install -r requirements.txt
   ```
6. Confira o arquivo `.env`: `DB_HOST=localhost`, `DB_PORT=3306`, `DB_USER=root`, `DB_PASSWORD=` (use a senha configurada no seu XAMPP) e `DB_NAME=senac_reserva`. Mantenha a chave `FLASK_SECRET_KEY` privada.
7. Execute:
   ```powershell
   python app.py
   ```
   Se o arquivo não tiver bloco de execução direta, use `flask --app app run --debug`.
8. Acesse `http://127.0.0.1:5000`.

## Relatórios PDF
Usuários com perfil Super Usuário ou Administrativo podem exportar relatórios de reservas, salas e usuários pelos botões nas respectivas telas. O relatório de reservas respeita os filtros informados na tela.

## Banco de dados — atenção
O arquivo `Banco_Dados.sql` que veio no ZIP principal é um cabeçalho de exportação do HeidiSQL, sem `CREATE TABLE` e sem dados. Por isso, esta versão **não importa nem altera automaticamente o banco**. Continue usando o banco já existente no XAMPP/HeidiSQL. Se precisar recriá-lo em outra máquina, será necessário exportar a estrutura real das tabelas a partir do seu HeidiSQL.

## E-mail
O envio de e-mails do projeto do colega não foi ativado nesta integração: ele exige credenciais SMTP/Brevo válidas, uma migração de banco e testes com uma conta real. Nenhuma senha ou chave SMTP foi inventada ou incluída. O restante do sistema e os relatórios PDF não dependem dessa configuração.

## Segurança
Não compartilhe o arquivo `.env` publicamente. Antes de publicar o sistema, desative o modo debug e gere uma nova chave secreta Flask.
