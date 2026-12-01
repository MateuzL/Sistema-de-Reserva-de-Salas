# Sistema de Reserva de Salas SENAC

Aplicação Flask com MySQL.

## Dependências

Instale com `pip install -r requirements.txt`.

## Configuração local

Copie `.env.example` para `.env` e preencha as variáveis com os dados do seu MySQL local. O arquivo `.env` não deve ser enviado ao Git.

## Deploy na Vercel

Ao importar o repositório, configure `ReservaSalasSenac` como Root Directory. A Vercel detecta automaticamente a aplicação Flask no `app.py`. Cadastre as variáveis de ambiente do banco e `FLASK_SECRET_KEY` nas configurações do projeto antes de publicar.
