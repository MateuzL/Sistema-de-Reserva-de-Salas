/* Calendário de reservas (FullCalendar) + horários livres calculados pelo servidor.
   Regras: salas abertas 24h; início/término livres (sem slots fixos); só dias
   totalmente ocupados ficam em vermelho; limite de um mês (validado também no backend). */
(function () {
    const raiz = document.getElementById('reserva-app');
    if (!raiz || typeof FullCalendar === 'undefined') return;

    const DIA = 1440;
    const cfg = {
        hoje: raiz.dataset.hoje,
        limite: raiz.dataset.limite,
        urlDias: raiz.dataset.urlDias,
        urlDia: raiz.dataset.urlDia,
        ignorar: raiz.dataset.ignorar || ''
    };
    const $ = (id) => document.getElementById(id);
    const el = {
        sala: $('id_sala'), calendario: $('calendario'), data: $('data_reserva'),
        titulo: $('res-titulo-dia'), aviso: $('res-aviso'),
        linhaWrap: $('res-linha-wrap'), linha: $('res-linha'), ticks: $('res-ticks'),
        listas: $('res-listas'), ocupados: $('res-ocupados'), livres: $('res-livres'),
        ini: $('hora_inicio'), fimVis: $('hora_fim_visivel'), fim: $('hora_fim'),
        meiaNoite: $('ate_meia_noite'), erro: $('res-erro'), enviar: $('res-enviar'),
        form: $('form-reserva')
    };

    let dataSel = null;
    let estadoDia = null;          // resposta de /api/disponibilidade/dia
    let lotados = new Set();
    let tokenDias = 0, tokenDia = 0;

    /* ---------- utilidades ---------- */
    const pad = (n) => String(n).padStart(2, '0');
    const fmt = (min) => pad(Math.floor(min / 60)) + ':' + pad(min % 60);
    const isoLocal = (d) => d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
    const brData = (iso) => iso.split('-').reverse().join('/');
    function somaDias(iso, n) {
        const [a, m, d] = iso.split('-').map(Number);
        return isoLocal(new Date(a, m - 1, d + n));
    }
    function paraMin(txt) {
        const m = /^(\d{1,2}):(\d{2})$/.exec((txt || '').trim());
        if (!m) return null;
        const v = Number(m[1]) * 60 + Number(m[2]);
        return (Number(m[2]) > 59 || v > DIA) ? null : v;
    }
    function parametros(obj) {
        const p = new URLSearchParams();
        Object.entries(obj).forEach(([k, v]) => { if (v !== '' && v != null) p.set(k, v); });
        return p.toString();
    }
    async function buscarJson(url) {
        const r = await fetch(url, { headers: { 'Accept': 'application/json' }, credentials: 'same-origin' });
        if (!r.ok) {
            let msg = 'Não foi possível consultar a disponibilidade.';
            try { msg = (await r.json()).erro || msg; } catch (e) { /* mantém a mensagem padrão */ }
            throw new Error(msg);
        }
        return r.json();
    }

    /* ---------- calendário ---------- */
    function marcarDias() {
        el.calendario.querySelectorAll('.fc-daygrid-day[data-date]').forEach((td) => {
            const d = td.getAttribute('data-date');
            td.classList.toggle('dia-lotado', lotados.has(d));
            td.classList.toggle('dia-selecionado', d === dataSel);
        });
    }

    async function carregarLotados(view) {
        const token = ++tokenDias;
        if (!el.sala.value) { lotados = new Set(); marcarDias(); return; }
        try {
            const url = cfg.urlDias + '?' + parametros({
                id_sala: el.sala.value,
                inicio: isoLocal(view.activeStart),
                fim: isoLocal(view.activeEnd),
                ignorar: cfg.ignorar
            });
            const dados = await buscarJson(url);
            if (token !== tokenDias) return;       // resposta antiga
            lotados = new Set(dados.dias_lotados);
        } catch (e) {
            if (token !== tokenDias) return;
            lotados = new Set();
            el.aviso.textContent = e.message;
        }
        marcarDias();
    }

    const foraDoPeriodo = (iso) => iso < cfg.hoje || iso > cfg.limite;

    // Navegação limitada ao mês de hoje e ao mês do limite (hoje + 1 mês)
    function atualizarNavegacao(view) {
        const mesAtual = isoLocal(view.currentStart).slice(0, 7);
        const prev = el.calendario.querySelector('.fc-prev-button');
        const next = el.calendario.querySelector('.fc-next-button');
        if (prev) prev.disabled = mesAtual <= cfg.hoje.slice(0, 7);
        if (next) next.disabled = mesAtual >= cfg.limite.slice(0, 7);
    }

    const calendario = new FullCalendar.Calendar(el.calendario, {
        locale: 'pt-br',
        initialView: 'dayGridMonth',
        initialDate: raiz.dataset.data || cfg.hoje,
        height: 'auto',
        fixedWeekCount: false,
        headerToolbar: { left: 'prev', center: 'title', right: 'next' },
        // dias passados e além do limite ficam cinza e não podem ser escolhidos
        dayCellClassNames: (arg) => foraDoPeriodo(isoLocal(arg.date)) ? ['fc-day-disabled'] : [],
        dateClick: (info) => { if (!foraDoPeriodo(info.dateStr)) selecionarData(info.dateStr); },
        datesSet: (info) => { atualizarNavegacao(info.view); marcarDias(); carregarLotados(info.view); }
    });
    calendario.render();

    /* ---------- painel do dia ---------- */
    function limparPainel(msg) {
        estadoDia = null;
        el.linhaWrap.classList.add('d-none');
        el.listas.classList.add('d-none');
        [el.ini, el.fimVis, el.meiaNoite].forEach((c) => { c.disabled = true; });
        if (msg) el.aviso.textContent = msg;
        validar();
    }

    async function selecionarData(iso) {
        if (!el.sala.value) {
            limparPainel('Escolha primeiro a sala.');
            el.titulo.textContent = 'Escolha uma sala';
            return;
        }
        dataSel = iso;
        el.data.value = iso;
        marcarDias();
        await carregarDia();
    }

    async function carregarDia() {
        if (!dataSel || !el.sala.value) return;
        const token = ++tokenDia;
        el.titulo.textContent = brData(dataSel);
        el.aviso.textContent = 'Carregando horários…';
        try {
            const dados = await buscarJson(cfg.urlDia + '?' + parametros({
                id_sala: el.sala.value, data: dataSel, ignorar: cfg.ignorar
            }));
            if (token !== tokenDia) return;
            estadoDia = dados;
        } catch (e) {
            if (token !== tokenDia) return;
            limparPainel(e.message);
            return;
        }
        desenharDia();
    }

    function bloco(classe, ini, fim) {
        const b = document.createElement('div');
        b.className = 'res-bloco ' + classe;
        b.style.left = (ini / DIA * 100) + '%';
        b.style.width = ((fim - ini) / DIA * 100) + '%';
        return b;
    }
    function chip(texto, classe, aoClicar) {
        const c = document.createElement(aoClicar ? 'button' : 'span');
        c.className = 'res-chip ' + classe;
        c.textContent = texto;
        if (aoClicar) { c.type = 'button'; c.addEventListener('click', aoClicar); }
        return c;
    }

    function desenharDia() {
        const d = estadoDia;
        el.aviso.textContent = d.totalmente_ocupado
            ? 'Este dia está totalmente ocupado nesta sala. Escolha outra data.'
            : (d.livres.length ? 'Defina o início e o término dentro de um intervalo livre.'
                               : 'Não há mais horários livres nesta data.');

        el.ocupados.replaceChildren();
        if (!d.ocupados.length) el.ocupados.append(chip('Nenhuma reserva neste dia', 'vazio'));
        d.ocupados.forEach((o) => el.ocupados.append(chip(fmt(o.inicio) + ' – ' + fmt(o.fim), 'ocupado')));

        el.livres.replaceChildren();
        if (!d.livres.length) el.livres.append(chip('Nenhum intervalo livre', 'vazio'));
        d.livres.forEach((l) => el.livres.append(chip(fmt(l.inicio) + ' – ' + fmt(l.fim), 'livre', () => {
            definirHorario(l.inicio, l.fim);
        })));

        el.ticks.replaceChildren();
        for (let h = 0; h <= 24; h += 3) {
            const s = document.createElement('span');
            s.style.left = (h / 24 * 100) + '%';
            s.textContent = pad(h) + 'h';
            el.ticks.append(s);
        }
        el.linhaWrap.classList.remove('d-none');
        el.listas.classList.remove('d-none');
        [el.ini, el.fimVis, el.meiaNoite].forEach((c) => { c.disabled = false; });
        desenharLinha();
        validar();
    }

    function desenharLinha() {
        el.linha.replaceChildren();
        if (!estadoDia) return;
        if (estadoDia.minimo > 0) el.linha.append(bloco('passado', 0, estadoDia.minimo));
        estadoDia.ocupados.forEach((o) => el.linha.append(bloco('ocupado', o.inicio, o.fim)));
        const { ini, fim } = lerHorario();
        if (ini != null && fim != null && fim > ini) el.linha.append(bloco('escolha', ini, fim));
    }

    /* ---------- horários escolhidos ---------- */
    function lerHorario() {
        return {
            ini: paraMin(el.ini.value),
            fim: el.meiaNoite.checked ? DIA : paraMin(el.fimVis.value)
        };
    }
    function definirHorario(ini, fim) {
        el.ini.value = fmt(ini);
        if (fim === DIA) {
            el.meiaNoite.checked = true;
            el.fimVis.value = '';
        } else {
            el.meiaNoite.checked = false;
            el.fimVis.value = fmt(fim);
        }
        validar();
    }

    function validar() {
        el.fimVis.disabled = !estadoDia || el.meiaNoite.checked;
        const { ini, fim } = lerHorario();
        el.fim.value = fim == null ? '' : (fim === DIA ? '24:00' : fmt(fim));
        desenharLinha();

        let erro = '';
        let ok = false;
        if (!estadoDia || !dataSel) {
            erro = '';
        } else if (ini == null || fim == null) {
            erro = '';
        } else if (ini >= DIA || fim <= ini) {
            erro = 'O horário final deve ser maior que o inicial.';
        } else if (!estadoDia.livres.some((l) => l.inicio <= ini && fim <= l.fim)) {
            erro = 'O período escolhido não cabe em um intervalo livre.';
        } else {
            ok = true;
        }
        el.erro.textContent = erro;
        el.erro.classList.toggle('d-none', !erro);
        el.enviar.disabled = !ok;
    }

    /* ---------- eventos ---------- */
    el.sala.addEventListener('change', () => {
        tokenDia++;
        carregarLotados(calendario.view);
        if (dataSel && el.sala.value) carregarDia();
        else if (!el.sala.value) { dataSel = null; el.data.value = ''; marcarDias(); limparPainel('Selecione a sala e clique em um dia do calendário.'); el.titulo.textContent = 'Escolha uma sala e uma data'; }
    });
    [el.ini, el.fimVis].forEach((c) => c.addEventListener('input', validar));
    el.meiaNoite.addEventListener('change', validar);
    el.form.addEventListener('submit', (ev) => {
        validar();
        if (el.enviar.disabled) ev.preventDefault();
    });

    /* ---------- estado inicial (edição) ---------- */
    if (raiz.dataset.data && el.sala.value) {
        dataSel = raiz.dataset.data;
        el.data.value = dataSel;
        const ini = paraMin(raiz.dataset.inicio), fim = paraMin(raiz.dataset.fim);
        carregarDia().then(() => { if (ini != null && fim != null) definirHorario(ini, fim); });
    }
})();
