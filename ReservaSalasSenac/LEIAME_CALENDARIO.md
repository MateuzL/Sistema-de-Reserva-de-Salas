# Calendário de reservas, perfil e troca de senha

## O que foi integrado nesta versão
- **Calendário FullCalendar** na tela *Nova Reserva* e na edição de reserva (`templates/_calendario_reserva.html`, `static/js/calendario_reserva.js`).
- **Meu Perfil** (`/perfil`) e **Alterar Senha** (`/alterar_senha`), com links em "Minha Conta" no menu lateral.
- Todas as funcionalidades que já existiam foram mantidas.

## Regras de disponibilidade
- Salas abertas **24 horas por dia**; o dia é o intervalo `[00:00, 24:00)`.
- Início e término **livres** (sem slots fixos). Para terminar à meia-noite há a opção "Terminar à meia-noite (24:00)", gravada como `24:00:00` na coluna `TIME`.
- Os intervalos livres são calculados no servidor a partir das reservas com status `Confirmada`.
- Somente o dia **totalmente ocupado** (união das reservas cobre as 24h, sem lacuna) fica em vermelho. Seleção em azul. Datas passadas ou além do limite ficam cinza.
- **Limite de um mês**: de hoje até hoje + 1 mês (31/01 → 28/02 ou 29/02). Validado no calendário e de novo no servidor, na criação e na edição.
- A proteção contra reservas simultâneas (`SELECT ... FOR UPDATE` na sala) foi mantida.

## Novos endpoints (exigem login)
- `GET /api/disponibilidade/dias?id_sala=&inicio=&fim=` → datas totalmente ocupadas.
- `GET /api/disponibilidade/dia?id_sala=&data=` → períodos reservados e intervalos livres.

## Observações
- Nenhuma mudança de banco é necessária. A coluna `hora_fim` precisa ser do tipo `TIME`.
- O filtro Jinja `hora` passou a exibir horários como `HH:MM` em *Minhas Reservas* e *Todas as Reservas* (necessário para mostrar `24:00`).
- O FullCalendar é carregado por CDN (jsdelivr), como o Bootstrap.
- Corrigido o estilo do título "Ajuda" no menu (`manu-titulo` → `menu-titulo`).
