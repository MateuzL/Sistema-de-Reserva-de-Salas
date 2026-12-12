# Sistema de Reserva de Salas — Senac

Sistema web de reserva de salas desenvolvido por [Mateus Leite](https://github.com/MateuzL) durante o curso **Técnico em Desenvolvimento de Sistemas do Senac**, para organizar a ocupação de salas e reduzir conflitos de horário.

## Sobre o projeto

A aplicação permite que usuários autenticados consultem a disponibilidade das salas e gerenciem reservas, com perfis de acesso diferentes para administração, docentes e recepção. O projeto foi construído como prática dos conteúdos do curso, unindo back-end em Python, banco de dados relacional e páginas web.

## Funcionalidades

- Login com perfis de usuário (administrador, docente e recepção).
- Cadastro, consulta, edição e cancelamento de reservas de salas.
- Verificação de disponibilidade e de conflitos de horário.
- Relatórios de reservas, incluindo exportação em PDF.
- Lembretes e notificações por e-mail.
- Página de perfil do usuário e área de suporte.

## Tecnologias

- **Python** com **Flask** no back-end.
- **MySQL** como banco de dados (via `mysql-connector-python`).
- **HTML**, **CSS** e **JavaScript** nas páginas (templates Jinja2).
- **ReportLab** para geração de relatórios em PDF.
- **python-dotenv** para configuração por variáveis de ambiente.

## Estrutura do repositório

```text
ReservaSalasSenac/
├── app.py              # aplicação Flask e rotas principais
├── email_service.py    # envio de e-mails e lembretes
├── requirements.txt    # dependências do projeto
├── templates/          # páginas HTML (Jinja2)
├── static/             # CSS, JavaScript e imagens
└── migrations/         # scripts de banco de dados
```

## Como executar

Pré-requisitos: Python 3 e um servidor MySQL acessível.

```bash
# entrar na pasta da aplicação
cd ReservaSalasSenac

# instalar as dependências
pip install -r requirements.txt

# configurar as variáveis de ambiente do banco de dados
# e iniciar a aplicação
python app.py
```

Depois de iniciar, acesse no navegador o endereço exibido no terminal.

## Aprendizados

- Organização de rotas e sessões em uma aplicação Flask.
- Modelagem e consultas em banco de dados MySQL.
- Validação de regras de negócio, como conflitos de horário entre reservas.
- Integração entre back-end, templates e arquivos estáticos.
- Geração de relatórios em PDF e envio de e-mails a partir do sistema.

## Status

Projeto de curso em desenvolvimento, criado para fins de estudo e prática no Senac.
