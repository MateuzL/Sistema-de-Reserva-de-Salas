import os
import calendar
from datetime import date, datetime, timedelta
from functools import wraps
from io import BytesIO
from xml.sax.saxutils import escape

import mysql.connector
from flask import Flask, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from mysql.connector import Error, IntegrityError
from dotenv import load_dotenv
from werkzeug.security import check_password_hash, generate_password_hash

from email_service import enviar_email, email_notificacao
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer


load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
if not app.secret_key:
    raise RuntimeError("Configure a CHAVE SECRETA no arquivo .env")

SUPERUSUARIO = 1
ADMINISTRATIVO = 2
DOCENTE = 3


def login_obrigatorio(funcao):
    @wraps(funcao)
    def verificar(*args, **kwargs):
        if "id_usuario" not in session:
            flash("Faça login para continuar.", "warning")
            return redirect(url_for("login"))

        return funcao(*args, **kwargs)

    return verificar


def perfil_obrigatorio(*perfis_permitidos):
    def decorador(funcao):
        @wraps(funcao)
        def verificar_perfil(*args, **kwargs):
            # Verificar se o usuario está autenticado
            if "id_usuario" not in session:
                flash("Realize o login para continuar.", "warning")
                return redirect(url_for("login"))
            # Recupera o perfil do usuário
            perfil_usuario = session.get("id_perfil")
            # Verifica se o perfil possui permissão
            if perfil_usuario not in perfis_permitidos:
                flash("Você não possui permissão para acessar esta página.", "danger")
                return redirect(url_for("dashboard"))
            return funcao(*args, **kwargs)

        return verificar_perfil

    return decorador


def conectar_banco():
    # ABRE A CONEXAO COM MYSQL USANDO O ARQUIVO .ENV
    return mysql.connector.connect(
        host=os.getenv("DB_HOST"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME"),
        port=int(os.getenv("DB_PORT", "3306")),
    )

MINUTOS_DIA = 24 * 60


def enviar_notificacao_usuario(email, nome, assunto, titulo, mensagem, detalhes=None):
    if not email:
        app.logger.warning("Notificação ignorada: usuário sem e-mail cadastrado.")
        return False
    texto, html = email_notificacao(titulo, f"Olá, {nome}!", mensagem, detalhes)
    return enviar_email(email, assunto, texto, html)


def enviar_notificacao_reserva(id_reserva, titulo, mensagem):
    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
            SELECT u.nome, u.email, s.nome AS nome_sala,
                   r.data_reserva, r.hora_inicio, r.hora_fim,
                   r.finalidade, r.status
            FROM reserva r
            INNER JOIN usuario u ON u.id_usuario = r.id_usuario
            INNER JOIN sala s ON s.id_sala = r.id_sala
            WHERE r.id_reserva = %s
        """, (id_reserva,))
        reserva = cursor.fetchone()
        if not reserva:
            app.logger.warning("Reserva %s não encontrada para notificação.", id_reserva)
            return False
        detalhes = [
            ("Sala", reserva["nome_sala"]),
            ("Data", reserva["data_reserva"].strftime("%d/%m/%Y")),
            ("Horário", f'{formatar_hora(reserva["hora_inicio"])} às {formatar_hora(reserva["hora_fim"])}'),
            ("Finalidade", reserva["finalidade"]),
            ("Situação", reserva["status"]),
        ]
        return enviar_notificacao_usuario(
            reserva["email"], reserva["nome"], titulo, titulo, mensagem, detalhes
        )
    except Exception:
        app.logger.exception("Não foi possível preparar o e-mail da reserva %s.", id_reserva)
        return False
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


def adicionar_um_mes(data_base):
    """Soma um mês; se o dia não existir no mês seguinte, usa o último dia
    (ex.: 31/01 -> 28/02 ou 29/02)."""
    ano = data_base.year + data_base.month // 12
    mes = data_base.month % 12 + 1
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, min(data_base.day, ultimo_dia))


def limite_agendamento(hoje=None):
    """Última data em que é permitido reservar (hoje + 1 mês)."""
    return adicionar_um_mes(hoje or date.today())


def hora_para_minutos(texto, permitir_24h=False):
    """'HH:MM' (ou 'HH:MM:00') -> minutos desde 00:00. '24:00' só vale como término."""
    partes = (texto or "").strip().split(":")
    if len(partes) == 3 and partes[2] in ("0", "00"):
        partes = partes[:2]
    if len(partes) != 2 or not all(p.isdigit() for p in partes):
        raise ValueError("Horário inválido.")
    horas, minutos = int(partes[0]), int(partes[1])
    if minutos > 59:
        raise ValueError("Horário inválido.")
    if horas == 24 and minutos == 0 and permitir_24h:
        return MINUTOS_DIA
    if horas > 23:
        raise ValueError("Horário inválido.")
    return horas * 60 + minutos


def minutos_para_sql(minutos):
    """Minutos -> 'HH:MM:SS' para o MySQL (1440 -> '24:00:00')."""
    return f"{minutos // 60:02d}:{minutos % 60:02d}:00"


def valor_para_minutos(valor):
    """Converte o TIME vindo do MySQL (timedelta) em minutos."""
    if isinstance(valor, timedelta):
        return int(valor.total_seconds() // 60)
    if hasattr(valor, "hour"):
        return valor.hour * 60 + valor.minute
    partes = str(valor).split(":")
    return int(partes[0]) * 60 + int(partes[1])


def unir_intervalos(intervalos):
    """Ordena e une intervalos sobrepostos ou contíguos (fim == início seguinte)."""
    unidos = []
    for inicio, fim in sorted(intervalos):
        if fim <= inicio:
            continue
        if unidos and inicio <= unidos[-1][1]:
            unidos[-1][1] = max(unidos[-1][1], fim)
        else:
            unidos.append([inicio, fim])
    return [(a, b) for a, b in unidos]


def calcular_livres(ocupados, minimo=0):
    """Intervalos livres de [minimo, 24:00) dado o resultado de unir_intervalos."""
    livres = []
    cursor_min = max(0, minimo)
    for inicio, fim in ocupados:
        if inicio > cursor_min:
            livres.append((cursor_min, inicio))
        cursor_min = max(cursor_min, fim)
    if cursor_min < MINUTOS_DIA:
        livres.append((cursor_min, MINUTOS_DIA))
    return livres


def dia_totalmente_ocupado(ocupados):
    """True só se a união das reservas cobre [00:00, 24:00) sem nenhuma lacuna."""
    return ocupados == [(0, MINUTOS_DIA)]


def minimo_inicio_hoje():
    """Menor minuto de início aceito hoje (o início deve ser posterior a agora)."""
    agora = datetime.now()
    return agora.hour * 60 + agora.minute + 1


def validar_janela_reserva(data_reserva, inicio_min, fim_min):
    """Regras de data/horário compartilhadas por criar e editar. Retorna erro ou None."""
    hoje = date.today()
    if inicio_min >= fim_min:
        return "O horário final deve ser maior que o inicial."
    if data_reserva < hoje:
        return "A data não pode estar no passado."
    limite = limite_agendamento(hoje)
    if data_reserva > limite:
        return f"Só é possível reservar até {limite:%d/%m/%Y} (limite de um mês de antecedência)."
    if data_reserva == hoje and inicio_min < minimo_inicio_hoje():
        return "Não é possível reservar um horário que já passou."
    return None


def buscar_reservas_confirmadas(cursor, id_sala, data_inicio, data_fim, ignorar_reserva=None):
    """{data: [(início_min, fim_min), ...]} das reservas confirmadas em [data_inicio, data_fim)."""
    sql = """
        SELECT data_reserva, hora_inicio, hora_fim
        FROM reserva
        WHERE id_sala = %s AND status = 'Confirmada'
          AND data_reserva >= %s AND data_reserva < %s
    """
    params = [id_sala, data_inicio, data_fim]
    if ignorar_reserva:
        sql += " AND id_reserva <> %s"
        params.append(ignorar_reserva)
    cursor.execute(sql, params)
    por_dia = {}
    for linha in cursor.fetchall():
        por_dia.setdefault(linha["data_reserva"], []).append((
            valor_para_minutos(linha["hora_inicio"]),
            valor_para_minutos(linha["hora_fim"]),
        ))
    return por_dia


@app.route("/api/disponibilidade/dias")
@login_obrigatorio
def api_disponibilidade_dias():
    """Datas totalmente ocupadas (24h cobertas) de uma sala em [inicio, fim)."""
    id_sala = request.args.get("id_sala", type=int)
    ignorar = request.args.get("ignorar", type=int)
    try:
        inicio = date.fromisoformat(request.args.get("inicio", ""))
        fim = date.fromisoformat(request.args.get("fim", ""))
    except ValueError:
        return jsonify(erro="Período inválido."), 400
    if not id_sala or fim <= inicio or (fim - inicio).days > 62:
        return jsonify(erro="Período inválido."), 400

    hoje = date.today()
    inicio = max(inicio, hoje)
    fim = min(fim, limite_agendamento(hoje) + timedelta(days=1))
    if fim <= inicio:
        return jsonify(dias_lotados=[])

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        por_dia = buscar_reservas_confirmadas(cursor, id_sala, inicio, fim, ignorar)
        lotados = sorted(
            dia.isoformat() for dia, itens in por_dia.items()
            if dia_totalmente_ocupado(unir_intervalos(itens))
        )
        return jsonify(dias_lotados=lotados)
    except Error:
        app.logger.exception("Falha ao consultar disponibilidade dos dias")
        return jsonify(erro="Não foi possível consultar a disponibilidade."), 500
    finally:
        if cursor: cursor.close()
        if conexao and conexao.is_connected(): conexao.close()


@app.route("/api/disponibilidade/dia")
@login_obrigatorio
def api_disponibilidade_dia():
    """Períodos reservados e intervalos livres de uma sala em uma data."""
    id_sala = request.args.get("id_sala", type=int)
    ignorar = request.args.get("ignorar", type=int)
    try:
        data_reserva = date.fromisoformat(request.args.get("data", ""))
    except ValueError:
        return jsonify(erro="Data inválida."), 400
    if not id_sala:
        return jsonify(erro="Sala inválida."), 400

    hoje = date.today()
    limite = limite_agendamento(hoje)
    if data_reserva < hoje or data_reserva > limite:
        return jsonify(erro=f"Escolha uma data entre {hoje:%d/%m/%Y} e {limite:%d/%m/%Y}."), 400

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        por_dia = buscar_reservas_confirmadas(
            cursor, id_sala, data_reserva, data_reserva + timedelta(days=1), ignorar)
        ocupados = unir_intervalos(por_dia.get(data_reserva, []))
        minimo = minimo_inicio_hoje() if data_reserva == hoje else 0
        livres = calcular_livres(ocupados, minimo)
        return jsonify(
            data=data_reserva.isoformat(),
            ocupados=[{"inicio": a, "fim": b} for a, b in ocupados],
            livres=[{"inicio": a, "fim": b} for a, b in livres],
            minimo=min(minimo, MINUTOS_DIA),
            totalmente_ocupado=dia_totalmente_ocupado(ocupados),
        )
    except Error:
        app.logger.exception("Falha ao consultar disponibilidade do dia")
        return jsonify(erro="Não foi possível consultar a disponibilidade."), 500
    finally:
        if cursor: cursor.close()
        if conexao and conexao.is_connected(): conexao.close()



@app.route("/")
def inicio():
    if session.get("id_usuario"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/administracao")
@perfil_obrigatorio(SUPERUSUARIO, ADMINISTRATIVO)
def administracao():
    return render_template("administracao.html")


@app.route("/salas")
@login_obrigatorio
def listar_salas():
    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
                SELECT id_sala, nome, capacidade, tipo,
                descricao, ativa
                FROM sala
                ORDER BY id_sala
                """)
        salas = cursor.fetchall()
        return render_template("salas.html", salas=salas)
    except Error:
        app.logger.exception("Falha ao consultar salas")
        return (
            render_template(
                "erro.html", mensagem="Não foi possivel consultar as salas"
            ),
            500,
        )
    finally:
        if cursor:
            cursor.close()
        if conexao and conexao.is_connected():
            conexao.close()


@app.route("/reservar", methods=["GET", "POST"])
@login_obrigatorio
def reservar():

    id_usuario = session["id_usuario"]

    if request.method == "GET":
        conexao = None
        cursor = None
        try:
            conexao = conectar_banco()
            cursor = conexao.cursor(dictionary=True)
            cursor.execute('SELECT id_sala, nome FROM sala WHERE ativa = 1 ORDER BY id_sala')
            salas = cursor.fetchall()
            return render_template("reservar.html", salas=salas, hoje=date.today().isoformat(),
                                   limite=limite_agendamento().isoformat())
        except Error:
            app.logger.exception('Falha ao carregar as salas')
            return render_template('erro.html', mensagem="Não foi possivel carregar o formulário."), 500
        finally:
            if cursor: cursor.close()
            if conexao and conexao.is_connected(): conexao.close()    

    
    #Lê e valida os dados enviados
    try:
        id_sala = int(request.form["id_sala"])
        data_reserva = date.fromisoformat(
            request.form["data_reserva"]
        )
        inicio_min = hora_para_minutos(request.form["hora_inicio"])
        fim_min = hora_para_minutos(request.form["hora_fim"], permitir_24h=True)
        finalidade = request.form["finalidade"].strip()

    except (KeyError, ValueError):
        flash("Preencha os campos com dados válidos.", "danger")
        return redirect("/reservar")

    # Horário, passado e limite de um mês (revalidado aqui, no servidor)
    erro_janela = validar_janela_reserva(data_reserva, inicio_min, fim_min)
    if erro_janela:
        flash(erro_janela, "danger")
        return redirect("/reservar")

    if not finalidade or len(finalidade) > 200:
        flash("A finalidade deve ter entre 1 e 200 caracteres.", "danger")
        return redirect("/reservar")

    hora_inicio = minutos_para_sql(inicio_min)
    hora_fim = minutos_para_sql(fim_min)

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        conexao.start_transaction()
#Bloqueia a linha da sala durante a transação
#Todas as operações que alterem reservas seguem este código
        cursor.execute("""
            SELECT id_sala FROM sala
            WHERE id_sala = %s AND ativa = 1
            FOR UPDATE
            """,(id_sala,))
        if cursor.fetchone() is None:
            conexao.rollback()
            flash("Sala inexistente ou inativa.", "danger")
            return redirect("/reservar")

        #Confere se o usuario temporario existe
        cursor.execute('SELECT id_usuario FROM usuario WHERE id_usuario = %s AND ativo = 1', (id_usuario,))
        if cursor.fetchone() is None:
            conexao.rollback()
            flash("Usuario de teste não cadastrado.")
            return redirect("/reservar")
        
        #Verifica conflito de horário
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM reserva
            WHERE id_sala = %s
                AND data_reserva = %s
                AND status = 'Confirmada'
                AND hora_inicio < %s
                AND hora_fim > %s
            """, (
                id_sala, data_reserva, hora_fim, hora_inicio))
        if cursor.fetchone()["total"] > 0:
            conexao.rollback()
            flash("Sala já reservada nesse horário.","warning")
            return redirect("/reservar")
        
        #Salva a reserva
        cursor.execute("""
            INSERT INTO reserva
            (id_usuario, id_sala, data_reserva,
            hora_inicio, hora_fim, finalidade, status)
            VALUES
            (%s, %s , %s , %s , %s , %s , %s)""",(
            id_usuario, id_sala, data_reserva,
            hora_inicio, hora_fim, finalidade, "Confirmada"
        ))
        id_reserva = cursor.lastrowid
        conexao.commit()
        enviar_notificacao_reserva(
            id_reserva, "Reserva confirmada",
            "Sua reserva foi registrada e está confirmada."
        )
        flash("Reserva realizada com sucesso!", "success")
        return redirect("/reservar")
    except Error:
        if conexao is not None and conexao.in_transaction:
            conexao.rollback()
            app.logger.exception("Erro ao salvar a reserva")
            flash("Erro ao cadastrar a reserva", "danger")
            return redirect(url_for("reservar"))
    finally:
        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip()
    senha = request.form.get("senha", "")

    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute(
            """
                SELECT id_usuario, nome, email, senha, id_perfil
                FROM usuario
                WHERE email = %s
                AND ativo = 1""",
            (email,),
        )

        usuario = cursor.fetchone()

        if not usuario or not check_password_hash(usuario["senha"], senha):
            flash("E-mail ou senha inválidos.", "danger")
            return redirect(url_for("login"))

        session.clear()

        session["id_usuario"] = usuario["id_usuario"]
        session["nome"] = usuario["nome"]
        session["id_perfil"] = usuario["id_perfil"]

        flash("Login realizado com sucesso!", "success")
        return redirect(url_for("dashboard"))
    except:
        app.logger.exception("Erro durante o login")
        flash("Não foi possivel realizar o login.", "danger")
        return redirect(url_for("login"))

    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/logout", methods=["POST"])
@login_obrigatorio
def logout():
    session.clear()
    flash("Você saiu do sistema.", "info")
    return redirect(url_for("login"))


@app.route("/minhas_reservas")
@login_obrigatorio
def minhas_reservas():
    id_usuario = session["id_usuario"]
    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute(
            """
                SELECT r.id_reserva, s.nome AS nome_sala,
                r.data_reserva, r.hora_inicio, r.hora_fim,
                r.finalidade, r.status 
                FROM reserva AS r
                INNER JOIN sala AS s ON r.id_sala = s.id_sala
                WHERE r.id_usuario = %s
                ORDER BY 
                r.data_reserva DESC,
                r.hora_inicio DESC""",
            (id_usuario,),
        )

        reservas = cursor.fetchall()
        return render_template("minhas_reservas.html", reservas=reservas)

    except Exception:
        app.logger.exception("Erro ao consultar reservas")
        flash("Não foi possível consultar suas reservas.", "danger")
        return redirect(url_for("dashboard"))

    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/dashboard")
@login_obrigatorio
def dashboard():
    return render_template("dashboard.html")


@app.route("/acompanhamento")
@perfil_obrigatorio(SUPERUSUARIO)
def acompanhamento():
    conexao = None
    cursor = None
    try:
        agora = datetime.now()
        hoje = agora.date()
        hora_atual = agora.time()
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("SELECT COUNT(*) AS total FROM sala WHERE ativa = 1")
        salas_ativas = cursor.fetchone()["total"]

        cursor.execute(
            """
            SELECT COUNT(*) AS total
            FROM reserva
            WHERE data_reserva = %s AND status = 'Confirmada'
        """,
            (hoje,),
        )
        reservas_hoje = cursor.fetchone()["total"]

        cursor.execute("SELECT COUNT(*) AS total FROM usuario WHERE ativo = 1")
        usuarios_ativos = cursor.fetchone()["total"]

        cursor.execute(
            """
            SELECT s.id_sala, s.nome,
                   EXISTS(
                       SELECT 1 FROM reserva r
                       WHERE r.id_sala = s.id_sala
                         AND r.data_reserva = %s
                         AND r.status = 'Confirmada'
                         AND r.hora_inicio <= %s
                         AND r.hora_fim > %s
                   ) AS ocupada,
                   (SELECT COUNT(*) FROM reserva r2
                    WHERE r2.id_sala = s.id_sala
                      AND r2.status = 'Confirmada') AS total_reservas
            FROM sala s
            WHERE s.ativa = 1
            ORDER BY s.nome
        """,
            (hoje, hora_atual, hora_atual),
        )
        ambientes = cursor.fetchall()
        salas_livres = sum(1 for sala in ambientes if not sala["ocupada"])

        cursor.execute("""
            SELECT s.nome, COUNT(r.id_reserva) AS total
            FROM sala s
            LEFT JOIN reserva r ON r.id_sala = s.id_sala
                                AND r.status = 'Confirmada'
            WHERE s.ativa = 1
            GROUP BY s.id_sala, s.nome
            ORDER BY total DESC, s.nome
            LIMIT 5
        """)
        reservas_por_sala = cursor.fetchall()
        max_reservas = max([item["total"] for item in reservas_por_sala] or [1])
        for item in reservas_por_sala:
            item["percentual"] = round(item["total"] * 100 / max_reservas)

        return render_template(
            "acompanhamento.html",
            salas_ativas=salas_ativas,
            reservas_hoje=reservas_hoje,
            salas_livres=salas_livres,
            usuarios_ativos=usuarios_ativos,
            ambientes=ambientes,
            reservas_por_sala=reservas_por_sala,
            atualizado=agora.strftime("%d/%m/%Y às %H:%M"),
        )
    except Error:
        app.logger.exception("Falha ao carregar painel de acompanhamento")
        return (
            render_template(
                "erro.html", mensagem="Não foi possível carregar o acompanhamento."
            ),
            500,
        )
    finally:
        if cursor:
            cursor.close()
        if conexao and conexao.is_connected():
            conexao.close()


@app.route("/reservas/<int:id_reserva>/editar", methods=["GET", "POST"])
@login_obrigatorio
def editar_reserva(id_reserva):
    id_usuario = session["id_usuario"]
    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        conexao.start_transaction()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
                SELECT
                id_reserva, id_usuario, id_sala, data_reserva,
                hora_inicio, hora_fim, finalidade, status
                FROM reserva
                WHERE id_reserva = %s
                AND id_usuario = %s
                AND status = 'Confirmada'
                """,(id_reserva, id_usuario))
        reserva = cursor.fetchone()

        if reserva is None:
            flash("Reserva não encontrada ou sem permissão.", "danger")
            return redirect( url_for("minhas_reservas"))
        
        cursor.execute("""
                SELECT id_sala, nome
                FROM sala
                WHERE ativa = 1
                ORDER BY nome""")
        salas = cursor.fetchall()

        if request.method == "GET":
            reserva["hora_inicio"] = formatar_hora(reserva["hora_inicio"])
            reserva["hora_fim"] = formatar_hora(reserva["hora_fim"])

            return render_template("editar_reserva.html", reserva=reserva, salas=salas,
                                   hoje=date.today().isoformat(),
                                   limite=limite_agendamento().isoformat())

        id_sala = request.form.get("id_sala", type=int)
        data_reserva = request.form.get("data_reserva", "")
        hora_inicio = request.form.get("hora_inicio", "")
        hora_fim = request.form.get("hora_fim", "")
        finalidade = request.form.get("finalidade", "").strip()

        if not all([
            id_sala,
            data_reserva,
            hora_inicio,
            hora_fim,
            finalidade
        ]):
            flash("Preencha todos os campos.", "warning")
            return redirect(request.url)
        try:
            data_obj = date.fromisoformat(data_reserva)
            inicio_min = hora_para_minutos(hora_inicio)
            fim_min = hora_para_minutos(hora_fim, permitir_24h=True)
        except ValueError:
            flash("Data ou horário inválido.", "danger")
            return redirect(request.url)
        erro_janela = validar_janela_reserva(data_obj, inicio_min, fim_min)
        if erro_janela:
            flash(erro_janela, "warning")
            return redirect(request.url)
        hora_inicio = minutos_para_sql(inicio_min)
        hora_fim = minutos_para_sql(fim_min)

        cursor.execute("""
                    SELECT id_sala
                    FROM sala
                    WHERE id_sala = %s
                    AND ativa = 1
                    FOR UPDATE""", (id_sala,))

        sala = cursor.fetchone()
        if sala is None:
            flash("A sala selecionada está indisponível.", "danger")
            return redirect(request.url)

        cursor.execute("""
                SELECT COUNT(*) AS total
                FROM reserva
                WHERE id_sala = %s
                AND data_reserva = %s
                AND status = 'Confirmada'
                AND hora_inicio < %s
                AND hora_fim > %s
                AND id_reserva <> %s""",
                (
                    id_sala,
                    data_reserva,
                    hora_fim,
                    hora_inicio,
                    id_reserva
                ))
        resultado = cursor.fetchone()
        if resultado["total"] > 0:
            flash("Já existe uma reserva nesse horário.", "danger")
            return redirect(request.url)

        cursor.execute("""
            UPDATE reserva
            SET
                id_sala = %s,
                data_reserva = %s,
                hora_inicio = %s,
                hora_fim = %s,
                finalidade = %s
                WHERE id_reserva = %s
                AND id_usuario = %s
                AND status = 'Confirmada'""",
                (
                    id_sala,
                    data_reserva,
                    hora_inicio,
                    hora_fim,
                    finalidade,
                    id_reserva,
                    id_usuario
                ))
        conexao.commit()
        enviar_notificacao_reserva(
            id_reserva, "Reserva alterada",
            "Os dados da sua reserva foram atualizados."
        )
        flash("Reserva atualizada com sucesso!","success")
        return redirect(url_for("minhas_reservas"))

    except Exception as erro:
        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao editar reserva")
        flash("Não foi possivel atualizar a reserva.", "danger")
        return redirect(url_for("minhas_reservas"))
        
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


def formatar_hora(valor):
    if isinstance(valor, timedelta):
        total_segundos = int(valor.total_seconds())
        horas = total_segundos // 3600
        minutos = (total_segundos % 3600) // 60

        return f"{horas:02d}:{minutos:02d}"
    return str(valor)[:5]


@app.route("/reservas/<int:id_reserva>/cancelar", methods=["POST"])
@login_obrigatorio
def cancelar_reserva(id_reserva):
    id_usuario = session["id_usuario"]
    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        conexao.start_transaction()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
            SELECT data_reserva, hora_inicio
            FROM reserva
            WHERE id_reserva = %s AND id_usuario = %s AND status = 'Confirmada'
            FOR UPDATE
        """, (id_reserva, id_usuario))
        reserva = cursor.fetchone()
        if reserva is None:
            conexao.rollback()
            flash("Reserva não encontrada.", "warning")
            return redirect(url_for("minhas_reservas"))
        hora_inicio = formatar_hora(reserva["hora_inicio"])
        inicio_evento = datetime.combine(reserva["data_reserva"], datetime.strptime(hora_inicio, "%H:%M").time())
        if inicio_evento <= datetime.now():
            conexao.rollback()
            flash("Não é possível cancelar uma reserva que já começou.", "warning")
            return redirect(url_for("minhas_reservas"))
        cursor.execute("""
            UPDATE reserva SET status = 'Cancelada'
            WHERE id_reserva = %s AND id_usuario = %s AND status = 'Confirmada'
        """, (id_reserva, id_usuario))
        conexao.commit()
        enviar_notificacao_reserva(
            id_reserva, "Reserva cancelada",
            "Sua reserva foi cancelada."
        )
        flash("Reserva cancelada com sucesso!", "success")
        return redirect(url_for("minhas_reservas"))
    except Exception:
        if conexao is not None:
            conexao.rollback()
        app.logger.exception("Erro ao cancelar a reserva")
        flash("Não foi possível cancelar a reserva.", "danger")
        return redirect(url_for("minhas_reservas"))
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/todas-reservas")
@perfil_obrigatorio(SUPERUSUARIO, ADMINISTRATIVO)
def todas_reservas():
    conexao = None
    cursor = None
    try:
        # Filtros recebidos pela URL: ?responsavel=&sala=&data=&status=
        responsavel = request.args.get("responsavel", "").strip()
        sala_filtro = request.args.get("sala", "").strip()
        data_filtro = request.args.get("data", "").strip()
        status_filtro = request.args.get("status", "").strip()

        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        condicoes = []
        parametros = []
        if responsavel:
            condicoes.append("u.nome LIKE %s")
            parametros.append(f"%{responsavel}%")
        if sala_filtro:
            condicoes.append("r.id_sala = %s")
            parametros.append(sala_filtro)
        if data_filtro:
            try:
                date.fromisoformat(data_filtro)
            except ValueError:
                flash("A data informada no filtro é inválida.", "warning")
                return redirect(url_for("todas_reservas"))
            condicoes.append("r.data_reserva = %s")
            parametros.append(data_filtro)
        if status_filtro in ("Confirmada", "Cancelada"):
            condicoes.append("r.status = %s")
            parametros.append(status_filtro)

        where_sql = ("WHERE " + " AND ".join(condicoes)) if condicoes else ""
        cursor.execute(
            f"""
                SELECT
                    r.id_reserva,
                    u.nome AS nome_usuario,
                    s.nome AS nome_sala,
                    r.id_sala,
                    r.data_reserva,
                    r.hora_inicio,
                    r.hora_fim,
                    r.finalidade,
                    r.status
                FROM reserva r
                INNER JOIN usuario u ON r.id_usuario = u.id_usuario
                INNER JOIN sala s ON r.id_sala = s.id_sala
                {where_sql}
                ORDER BY r.data_reserva DESC, r.hora_inicio DESC
                """,
            parametros,
        )
        reservas = cursor.fetchall()

        cursor.execute("SELECT id_sala, nome FROM sala ORDER BY nome")
        salas = cursor.fetchall()
        return render_template(
            "todas_reservas.html",
            reservas=reservas,
            salas=salas,
            filtros={
                "responsavel": responsavel,
                "sala": sala_filtro,
                "data": data_filtro,
                "status": status_filtro,
            },
        )

    except Exception:
        app.logger.exception("Erro ao consultar todas as reservas.")
        flash("Não foi possível consultar as reservas.", "danger")
        return redirect(url_for("dashboard"))
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


# ==========================================
# RELATÓRIOS GERENCIAIS EM PDF
# Acesso exclusivo ao Super Usuário
# ==========================================


@app.route("/relatorios/<tipo>")
@perfil_obrigatorio(SUPERUSUARIO, ADMINISTRATIVO)
def relatorio_gerencial(tipo):
    tipos_permitidos = {"reservas", "salas", "usuarios"}
    if tipo not in tipos_permitidos:
        flash("Relatório não encontrado.", "danger")
        return redirect(url_for("dashboard"))

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        if tipo == "reservas":
            responsavel = request.args.get("responsavel", "").strip()
            sala_filtro = request.args.get("sala", "").strip()
            data_filtro = request.args.get("data", "").strip()
            status_filtro = request.args.get("status", "").strip()
            condicoes, parametros = [], []

            if responsavel:
                condicoes.append("u.nome LIKE %s")
                parametros.append(f"%{responsavel}%")
            if sala_filtro:
                try:
                    sala_id = int(sala_filtro)
                    if sala_id <= 0:
                        raise ValueError
                    condicoes.append("r.id_sala = %s")
                    parametros.append(sala_id)
                except ValueError:
                    sala_filtro = ""
            if data_filtro:
                try:
                    date.fromisoformat(data_filtro)
                    condicoes.append("r.data_reserva = %s")
                    parametros.append(data_filtro)
                except ValueError:
                    data_filtro = ""
            if status_filtro in ("Confirmada", "Cancelada"):
                condicoes.append("r.status = %s")
                parametros.append(status_filtro)
            else:
                status_filtro = ""

            where_sql = "WHERE " + " AND ".join(condicoes) if condicoes else ""
            cursor.execute(
                f"""
                SELECT r.id_reserva, u.nome AS responsavel, s.nome AS sala,
                       r.data_reserva, r.hora_inicio, r.hora_fim,
                       r.finalidade, r.status
                FROM reserva r
                INNER JOIN usuario u ON r.id_usuario = u.id_usuario
                INNER JOIN sala s ON r.id_sala = s.id_sala
                {where_sql}
                ORDER BY r.data_reserva DESC, r.hora_inicio DESC
            """,
                parametros,
            )
            registros = cursor.fetchall()
            cabecalhos = [
                "ID",
                "Responsável",
                "Sala",
                "Data",
                "Início",
                "Fim",
                "Finalidade",
                "Status",
            ]
            linhas = [
                [
                    r["id_reserva"],
                    r["responsavel"],
                    r["sala"],
                    r["data_reserva"].strftime("%d/%m/%Y"),
                    formatar_hora(r["hora_inicio"]),
                    formatar_hora(r["hora_fim"]),
                    r["finalidade"],
                    r["status"],
                ]
                for r in registros
            ]
            titulo = "Relatório Gerencial - Todas as Reservas"
            orientacao = landscape(A4)

        elif tipo == "salas":
            cursor.execute("""
                SELECT id_sala, nome, capacidade, tipo, descricao, ativa
                FROM sala ORDER BY nome
            """)
            registros = cursor.fetchall()
            cabecalhos = ["ID", "Nome", "Capacidade", "Tipo", "Descrição", "Status"]
            linhas = [
                [
                    r["id_sala"],
                    r["nome"],
                    r["capacidade"],
                    r["tipo"],
                    r["descricao"] or "",
                    "Ativa" if r["ativa"] == 1 else "Inativa",
                ]
                for r in registros
            ]
            titulo = "Relatório Gerencial - Gerenciamento de Salas"
            orientacao = A4

        else:
            cursor.execute("""
                SELECT u.id_usuario, u.nome, u.email, p.nome AS perfil, u.ativo
                FROM usuario u
                INNER JOIN perfil p ON p.id_perfil = u.id_perfil
                ORDER BY u.nome
            """)
            registros = cursor.fetchall()
            cabecalhos = ["ID", "Nome", "E-mail", "Perfil", "Status"]
            linhas = [
                [
                    r["id_usuario"],
                    r["nome"],
                    r["email"],
                    r["perfil"],
                    "Ativo" if r["ativo"] == 1 else "Inativo",
                ]
                for r in registros
            ]
            titulo = "Relatório Gerencial - Gerenciamento de Usuários"
            orientacao = A4

        buffer = BytesIO()
        documento = SimpleDocTemplate(
            buffer,
            pagesize=orientacao,
            rightMargin=12 * mm,
            leftMargin=12 * mm,
            topMargin=15 * mm,
            bottomMargin=15 * mm,
        )
        estilos = getSampleStyleSheet()
        estilo_titulo = ParagraphStyle(
            "TituloRelatorio",
            parent=estilos["Title"],
            alignment=TA_CENTER,
            fontSize=15,
            leading=19,
            spaceAfter=8,
        )
        estilo_celula = ParagraphStyle(
            "CelulaRelatorio",
            parent=estilos["BodyText"],
            fontSize=7,
            leading=9,
            wordWrap="CJK",
        )
        conteudo = [
            Paragraph(escape(titulo), estilo_titulo),
            Paragraph("Sistema SENAC Reserva", estilos["Normal"]),
            Paragraph(
                "Gerado em: " + datetime.now().strftime("%d/%m/%Y às %H:%M:%S"),
                estilos["Normal"],
            ),
            Paragraph("Total de registros: " + str(len(linhas)), estilos["Normal"]),
            Spacer(1, 8),
        ]
        tabela_dados = [
            [
                Paragraph("<b>" + escape(str(c)) + "</b>", estilo_celula)
                for c in cabecalhos
            ]
        ]
        for linha in linhas:
            tabela_dados.append(
                [
                    Paragraph(
                        escape(str(valor if valor is not None else "")), estilo_celula
                    )
                    for valor in linha
                ]
            )

        largura_util = orientacao[0] - 24 * mm
        tabela = Table(
            tabela_dados,
            colWidths=[largura_util / len(cabecalhos)] * len(cabecalhos),
            repeatRows=1,
            hAlign="LEFT",
        )
        tabela.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#263746")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#B8C2CC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#F1F4F7")],
                    ),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        conteudo.append(tabela)
        documento.build(conteudo)
        buffer.seek(0)
        nome_arquivo = f"relatorio_{tipo}_{date.today().isoformat()}.pdf"
        return send_file(
            buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=nome_arquivo,
        )

    except Exception:
        app.logger.exception("Erro ao gerar relatório gerencial.")
        flash("Não foi possível gerar o relatório em PDF.", "danger")
        destino = {
            "reservas": "todas_reservas",
            "salas": "gerenciar_salas",
            "usuarios": "listar_usuarios",
        }[tipo]
        return redirect(url_for(destino))
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/usuarios")
@perfil_obrigatorio(SUPERUSUARIO)
def listar_usuarios():
    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)
    try:
        cursor.execute("""
                SELECT
                    u.id_usuario,
                    u.nome,
                    u.email,
                    u.ativo,
                    p.nome AS nome_perfil
                FROM usuario u
                INNER JOIN perfil p
                    ON u.id_perfil = p.id_perfil
                ORDER BY u.nome
                """)
        usuarios = cursor.fetchall()
        return render_template("usuarios.html", usuarios=usuarios)
    finally:
        cursor.close()
        conexao.close()


@app.route("/usuarios/cadastrar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def cadastrar_usuario():
    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute("""
                SELECT id_perfil, nome
                FROM perfil
                ORDER BY id_perfil
            """)
        perfis = cursor.fetchall()

        if request.method == "POST":
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()
            senha = request.form.get("senha", "")
            id_perfil = request.form.get("id_perfil", type=int)

            if not all([nome, email, senha, id_perfil]):
                flash("Preencha todos os campos", "warning")
                return redirect(request.url)
            if len(nome) > 100 or len(email) > 120:
                flash("Nome ou e-mail muito longo.", "warning")
                return redirect(request.url)
            if "@" not in email:
                flash("Informe um e-mail válido.", "warning")
                return redirect(request.url)
            if id_perfil not in [p["id_perfil"] for p in perfis]:
                flash("Perfil inválido", "warning")
                return redirect(request.url)
            if len(senha) < 8:
                flash("A senha deve possui pelo menos 8 caracteres.", "warning")
                return redirect(request.url)
            senha_hash = generate_password_hash(senha)

            cursor.execute(
                """
                    INSERT INTO usuario
                        (id_perfil, nome, email, senha, ativo)
                    VALUES
                        (%s, %s, %s, %s, 1)
                    """,
                (id_perfil, nome, email, senha_hash),
            )
            conexao.commit()
            flash("Usuário cadastrado com sucesso!", "success")
            return redirect(url_for("listar_usuarios"))
        return render_template("cadastrar_usuario.html", perfis=perfis)

    except IntegrityError as erro:
        conexao.rollback()
        if erro.errno == 1062:
            flash("este e-mail já está cadastrado.", "warning")
        else:
            app.logger.exception("Erro de integridade")
            flash("Não foi possivel cadastrar.", "danger")
        return redirect(request.url)
    finally:
        cursor.close()
        conexao.close()


@app.route("/usuarios/<int:id_usuario>/editar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def editar_usuario(id_usuario):

    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)

    try:

        if request.method == "POST":

            cursor.execute("""
                SELECT id_perfil
                FROM perfil
                WHERE id_perfil = 1
                FOR UPDATE
            """)

            cursor.fetchone()

        # Busca o usuário
        cursor.execute(
            """
            SELECT id_usuario, nome, email,
                   id_perfil, ativo
            FROM usuario
            WHERE id_usuario = %s
        """,
            (id_usuario,),
        )

        usuario = cursor.fetchone()

        if usuario is None:

            flash("Usuário não encontrado.", "danger")

            return redirect(url_for("listar_usuarios"))

        # Busca os perfis
        cursor.execute("""
            SELECT id_perfil, nome
            FROM perfil
            ORDER BY id_perfil
        """)

        perfis = cursor.fetchall()

        if request.method == "POST":

            nome = request.form.get("nome", "").strip()

            email = request.form.get("email", "").strip().lower()

            id_perfil = request.form.get("id_perfil", type=int)

            if not all([nome, email, id_perfil]):

                flash("Preencha todos os campos.", "warning")

                return redirect(request.url)

            if len(nome) > 100 or len(email) > 120:

                flash("Nome ou e-mail muito longo.", "warning")

                return redirect(request.url)

            if "@" not in email:

                flash("Informe um e-mail válido.", "warning")

                return redirect(request.url)

            if id_perfil not in [p["id_perfil"] for p in perfis]:

                flash("Perfil inválido.", "warning")

                return redirect(request.url)

            # Impede alteração do próprio perfil
            if id_usuario == session["id_usuario"] and id_perfil != SUPERUSUARIO:

                flash("Você não pode remover seu próprio perfil.", "warning")

                return redirect(request.url)

            # Preserva o último Super Usuário
            if (
                usuario["ativo"] == 1
                and usuario["id_perfil"] == SUPERUSUARIO
                and id_perfil != SUPERUSUARIO
            ):

                cursor.execute("""
                    SELECT COUNT(*) AS total
                    FROM usuario
                    WHERE id_perfil = 1
                    AND ativo = 1
                """)

                if cursor.fetchone()["total"] <= 1:

                    flash("Mantenha pelo menos um Super Usuário ativo.", "warning")

                    return redirect(request.url)

            # ATENÇÃO: UPDATE FORA DO IF ANTERIOR
            cursor.execute(
                """
                UPDATE usuario
                SET nome = %s,
                    email = %s,
                    id_perfil = %s
                WHERE id_usuario = %s
            """,
                (nome, email, id_perfil, id_usuario),
            )

            conexao.commit()

            if id_usuario == session["id_usuario"]:

                session["nome"] = nome

            flash("Usuário atualizado com sucesso!", "success")

            return redirect(url_for("listar_usuarios"))

        # Retorno para requisição GET
        return render_template("editar_usuario.html", usuario=usuario, perfis=perfis)

    except IntegrityError as erro:

        conexao.rollback()

        if erro.errno == 1062:

            flash("Este e-mail já está em uso.", "warning")

        else:

            app.logger.exception("Erro de integridade")

            flash("Não foi possível atualizar.", "danger")

        return redirect(request.url)

    except Error:

        conexao.rollback()

        app.logger.exception("Erro ao editar usuário")

        flash("Erro ao atualizar o usuário.", "danger")

        return redirect(request.url)

    finally:

        cursor.close()
        conexao.close()


@app.route("/usuarios/<int:id_usuario>/status", methods=["POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def alterar_status_usuario(id_usuario):
    if id_usuario == session["id_usuario"]:
        flash("Você não pode desativar sua própria conta.", "warning")
        return redirect(url_for("listar_usuarios"))

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        conexao.start_transaction()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute(
            """
                SELECT ativo, id_perfil
                FROM usuario
                WHERE id_usuario = %s
                FOR UPDATE
                """,
            (id_usuario,),
        )
        usuario = cursor.fetchone()

        if usuario is None:
            conexao.rollback()
            flash("Usuário não encontrado.", "danger")
            return redirect(url_for("listar_usuarios"))

        novo_status = 0 if usuario["ativo"] == 1 else 1

        if novo_status == 0 and usuario["id_perfil"] == SUPERUSUARIO:
            cursor.execute(
                """
                    SELECT COUNT(*) AS total
                    FROM usuario
                    WHERE id_perfil = %s AND ativo = 1
                    """,
                (SUPERUSUARIO,),
            )
            if cursor.fetchone()["total"] <= 1:
                conexao.rollback()
                flash("Não é possível desativar o último superusuário.", "warning")
                return redirect(url_for("listar_usuarios"))

        cursor.execute(
            """
                UPDATE usuario
                SET ativo = %s
                WHERE id_usuario = %s
                """,
            (novo_status, id_usuario),
        )

        reservas_canceladas = 0
        if novo_status == 0:
            # Cancela apenas reservas confirmadas cujo início ainda está no futuro.
            cursor.execute(
                """
                    UPDATE reserva
                    SET status = 'Cancelada'
                    WHERE id_usuario = %s
                      AND status = 'Confirmada'
                      AND (
                          data_reserva > CURDATE()
                          OR (data_reserva = CURDATE() AND hora_inicio > CURTIME())
                      )
                    """,
                (id_usuario,),
            )
            reservas_canceladas = cursor.rowcount

        conexao.commit()
        if novo_status == 0:
            flash(
                f"Usuário desativado. {reservas_canceladas} reserva(s) futura(s) cancelada(s).",
                "success",
            )
        else:
            flash("Usuário reativado com sucesso.", "success")
        return redirect(url_for("listar_usuarios"))

    except Exception:
        if conexao is not None:
            conexao.rollback()
        app.logger.exception("Erro ao alterar o status do usuário")
        flash("Não foi possível alterar o status do usuário.", "danger")
        return redirect(url_for("listar_usuarios"))
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/usuarios/<int:id_usuario>/senha", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def redefinir_senha(id_usuario):

    conexao = conectar_banco()

    cursor = conexao.cursor(dictionary=True)

    try:

        cursor.execute(
            """
            SELECT id_usuario, nome
            FROM usuario
            WHERE id_usuario = %s
        """,
            (id_usuario,),
        )

        usuario = cursor.fetchone()

        if usuario is None:

            flash("Usuário não encontrado.", "danger")

            return redirect(url_for("listar_usuarios"))

        if request.method == "POST":

            senha = request.form.get("senha", "")

            confirmar = request.form.get("confirmar_senha", "")

            if len(senha) < 8:

                flash("A senha deve ter pelo menos 8 caracteres.", "warning")

                return redirect(request.url)

            if senha != confirmar:

                flash("As senhas não coincidem.", "warning")

                return redirect(request.url)

            senha_hash = generate_password_hash(senha)

            cursor.execute(
                """
                UPDATE usuario
                SET senha = %s
                WHERE id_usuario = %s
            """,
                (senha_hash, id_usuario),
            )

            conexao.commit()

            flash("Senha redefinida com sucesso!", "success")

            return redirect(url_for("listar_usuarios"))

        return render_template("redefinir_senha.html", usuario=usuario)

    finally:

        cursor.close()
        conexao.close()


@app.before_request
def verificar_usuario_ativo():

    if request.endpoint == "static":

        return

    id_usuario = session.get("id_usuario")

    if id_usuario is None:

        return

    conexao = conectar_banco()

    cursor = conexao.cursor(dictionary=True)

    try:

        cursor.execute(
            """
            SELECT ativo, id_perfil, nome
            FROM usuario
            WHERE id_usuario = %s
        """,
            (id_usuario,),
        )

        usuario = cursor.fetchone()

        if usuario is None or usuario["ativo"] == 0:

            session.clear()

            flash("Sua conta está desativada ou indisponível.", "warning")

            return redirect(url_for("login"))

        session["id_perfil"] = usuario["id_perfil"]

        session["nome"] = usuario["nome"]

    finally:

        cursor.close()
        conexao.close()


# ==========================================
# CRUD DE SALAS - LISTAGEM ADMINISTRATIVA
# ==========================================


@app.route("/salas/gerenciar")
@perfil_obrigatorio(SUPERUSUARIO)
def gerenciar_salas():

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
            SELECT
                id_sala,
                nome,
                capacidade,
                tipo,
                descricao,
                ativa
            FROM sala
            ORDER BY nome
        """)

        salas = cursor.fetchall()

        return render_template("gerenciar_salas.html", salas=salas)

    except Error:

        app.logger.exception("Erro ao consultar salas")

        flash("Não foi possível consultar as salas.", "danger")

        return redirect(url_for("dashboard"))

    finally:

        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


# ==========================================
# CADASTRAR SALA
# ==========================================


@app.route("/salas/cadastrar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def cadastrar_sala():

    # Exibe o formulário
    if request.method == "GET":

        return render_template("cadastrar_salas.html")

    # Recebe os dados
    nome = request.form.get("nome", "").strip()

    capacidade = request.form.get("capacidade", type=int)

    tipo = request.form.get("tipo", "").strip()

    descricao = request.form.get("descricao", "").strip()

    # Valida os campos obrigatórios
    if not nome or not tipo or capacidade is None:

        flash("Preencha todos os campos.", "warning")

        return redirect(request.url)

    if capacidade <= 0:

        flash("Capacidade inválida.", "warning")

        return redirect(request.url)

    # Valida os limites do banco
    if len(nome) > 50 or len(tipo) > 30 or len(descricao) > 200:

        flash("Limite de caracteres excedido.", "warning")

        return redirect(request.url)

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        cursor = conexao.cursor()

        cursor.execute(
            """
            INSERT INTO sala
            (
                nome,
                capacidade,
                tipo,
                descricao,
                ativa
            )
            VALUES (%s, %s, %s, %s, 1)
        """,
            (nome, capacidade, tipo, descricao),
        )

        conexao.commit()

        flash("Sala cadastrada com sucesso!", "success")

        return redirect(url_for("gerenciar_salas"))

    except IntegrityError as erro:

        if conexao is not None:
            conexao.rollback()

        if erro.errno == 1062:

            flash("Já existe uma sala com esse nome.", "warning")

        else:

            app.logger.exception("Erro de integridade")

            flash("Dados inválidos.", "danger")

        return redirect(request.url)

    except Error:

        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao cadastrar sala")

        flash("Não foi possível cadastrar a sala.", "danger")

        return redirect(request.url)

    finally:

        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


# ==========================================
# EDITAR SALA
# ==========================================


@app.route("/salas/<int:id_sala>/editar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def editar_sala(id_sala):

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        cursor = conexao.cursor(dictionary=True)

        # Busca a sala
        cursor.execute(
            """
            SELECT *
            FROM sala
            WHERE id_sala = %s
        """,
            (id_sala,),
        )

        sala = cursor.fetchone()

        if sala is None:

            flash("Sala não encontrada.", "danger")

            return redirect(url_for("gerenciar_salas"))

        # Exibe o formulário
        if request.method == "GET":

            return render_template("editar_sala.html", sala=sala)

        # Recebe os dados alterados
        nome = request.form.get("nome", "").strip()

        capacidade = request.form.get("capacidade", type=int)

        tipo = request.form.get("tipo", "").strip()

        descricao = request.form.get("descricao", "").strip()

        # Validação
        if not nome or not tipo or capacidade is None:

            flash("Preencha todos os campos.", "warning")

            return redirect(request.url)

        if capacidade <= 0:

            flash("Capacidade inválida.", "warning")

            return redirect(request.url)

        if len(nome) > 50 or len(tipo) > 30 or len(descricao) > 200:

            flash("Limite de caracteres excedido.", "warning")

            return redirect(request.url)

        # Atualiza a sala
        cursor.execute(
            """
            UPDATE sala
            SET nome = %s,
                capacidade = %s,
                tipo = %s,
                descricao = %s
            WHERE id_sala = %s
        """,
            (nome, capacidade, tipo, descricao, id_sala),
        )

        conexao.commit()

        flash("Sala atualizada com sucesso!", "success")

        return redirect(url_for("gerenciar_salas"))

    except IntegrityError as erro:

        if conexao is not None:
            conexao.rollback()

        if erro.errno == 1062:

            flash("Já existe uma sala com esse nome.", "warning")

        else:

            app.logger.exception("Erro de integridade")

            flash("Dados inválidos.", "danger")

        return redirect(request.url)

    except Error:

        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao editar sala")

        flash("Não foi possível editar a sala.", "danger")

        return redirect(url_for("gerenciar_salas"))

    finally:

        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


# ==========================================
# ATIVAR OU DESATIVAR SALA
# ==========================================


@app.route("/salas/<int:id_sala>/status", methods=["POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def alterar_status_sala(id_sala):

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        conexao.start_transaction()

        cursor = conexao.cursor(dictionary=True)

        # Bloqueia o registro durante a operação
        cursor.execute(
            """
            SELECT id_sala, ativa
            FROM sala
            WHERE id_sala = %s
            FOR UPDATE
        """,
            (id_sala,),
        )

        sala = cursor.fetchone()

        if sala is None:

            conexao.rollback()

            flash("Sala não encontrada.", "danger")

            return redirect(url_for("gerenciar_salas"))

        # Inverte o status
        if sala["ativa"] == 1:

            novo_status = 0

        else:

            novo_status = 1

        # Verifica reservas antes de desativar
        if novo_status == 0:

            cursor.execute(
                """
                SELECT COUNT(*) AS total
                FROM reserva
                WHERE id_sala = %s
                AND status = 'Confirmada'
                AND (
                    data_reserva > CURDATE()
                    OR (
                        data_reserva = CURDATE()
                        AND hora_fim > CURTIME()
                    )
                )
            """,
                (id_sala,),
            )

            resultado = cursor.fetchone()

            if resultado["total"] > 0:

                conexao.rollback()

                flash("Esta sala possui reservas pendentes.", "warning")

                return redirect(url_for("gerenciar_salas"))

        # Atualiza o status
        cursor.execute(
            """
            UPDATE sala
            SET ativa = %s
            WHERE id_sala = %s
        """,
            (novo_status, id_sala),
        )

        conexao.commit()

        if novo_status == 1:

            flash("Sala ativada com sucesso!", "success")

        else:

            flash("Sala desativada com sucesso!", "success")

        return redirect(url_for("gerenciar_salas"))

    except Error:

        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao alterar status")

        flash("Não foi possível alterar o status.", "danger")

        return redirect(url_for("gerenciar_salas"))

    finally:

        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


# ======================================
# CENTRAL DE SUPORTE TÉCNICO
# ======================================


@app.route("/suporte")
@login_obrigatorio
def suporte():

    equipe = [
        {
            "nome": "Wander Luiz",
            "cargo": "Docente do Curso de Desenvolvimento de Sistemas",
            "descricao": "Responsável pela orientação no desenvolvimento do sistema.",
            "foto": "Perfil.jpg",
            "telefone": "(67) 99631-7498",
            "whatsapp": "+55 67 9631-7498",
            "email": "wander.flores@ms.senac.br",
        },
        {
            "nome": "Leonardo Almeida Cruz",
            "cargo": "Suporte Operacional",
            "descricao": "Responsável pelo gerenciamento de usuario.",
            "foto": "suporte2.jpg",
            "telefone": "(67) 98448-0429",
            "whatsapp": "+55 67 98448-0429",
            "email": "leonardoalmeidac29@gmail.com",
        },
        {
            "nome": "Carlos Eduardo",
            "cargo": "Suporte Operacional",
            "descricao": "Responsável pela autenticação do sistema.",
            "foto": "perfil 3.jpeg",
            "telefone": "(67) 99271-1809",
            "whatsapp": "+55 67 9271-1809",
            "email": "edu09kp@gmail.com",
        },
        {
            "nome": "Dayane Lopes",
            "cargo": "Suporte Operacional",
            "descricao": "Responsável pelo gerenciamento de salas.",
            "foto": "suporte2.jpg",
            "telefone": "(67) 99295-1814",
            "whatsapp": "+55 67 9295-1814",
            "email": "daylopes.dev@gmail.com",
        },
        {
            "nome": "Jullya",
            "cargo": "Responsável pelo gerenciamento de reservas.",
            "descricao": "Responsável pelo gerenciamento de reservas.",
            "foto": "suporte2.jpg",
            "telefone": "67 99149-9133",
            "whatsapp": "+55 67 9149-9133",
            "email": "jullya62456286@aluno.ms.senac.br",
        },
        {
            "nome": "Fabio severiano",
            "cargo": "Responsável pelo banco de dados.",
            "descricao": "Responsável pelo banco de dados.",
            "foto": "perfil 2.jpeg",
            "telefone": "(67) 99962-1207",
            "whatsapp": "+55 (67) 9962-1207",
            "email": "fabio62449006@aluno.ms.senac.br",
        },
        {
            "nome": "Mateus",
            "cargo": "Responsável pelo Front end.",
            "descricao": "Responsável pelo Front end.",
            "foto": "suporte2.jpg",
            "telefone": "(11) 95816-1406",
            "whatsapp": "+55 (11) 95816-1406",
            "email": "mateuzl.dev02@outlook.com",
        },
        {
            "nome": "Enrique Martins",
            "cargo": "Responsável pela qualidade de homologação",
            "descricao": "Responsável pelos indicadores e relatorios.",
            "foto": "suporte2.jpg",
            "telefone": "(67) 9281-1138",
            "whatsapp": "+55 (67) 9962-1207",
            "email": "enrique57968236@aluno.ms.senac.br",
        },
        {
            "nome": "Felipe",
            "cargo": "Responsável pelos indicadores e relatorios.",
            "descricao": "Responsável pelos indicadores e relatorios.",
            "foto": "fts/perfil 1.jpeg",
            "telefone": "(67) 98118-3553",
            "whatsapp": "+55 (67) 98118-3553",
            "email": "felipe18655636@aluno.ms.senac.br",
        },
        {
            "nome": "Freddy",
            "cargo": "Responsável pela segurança da informação",
            "descricao": "Responsável pela segurança da informação.",
            "foto": "freddy.jgp",
            "telefone": "+55 67 98188-2495",
            "whatsapp": "+55 (67) 8188-2495",
            "email": "freddy53932266@aluno.ms.senac.br",
        },
        {
            "nome": "Vinicius",
            "cargo": "Responsável pela segurança da informação",
            "descricao": "Responsável pela segurança da informação.",
            "foto": "vini.jpeg",
            "telefone": "+55 67 99731-0812",
            "whatsapp": "+55 (67) 9731-0812",
            "email": "vinicius62506566@aluno.ms.senac.br",
        },
        {
            "nome": "Pedro",
            "cargo": "Responsável pela segurança da informação",
            "descricao": "Responsável pela segurança da informação.",
            "foto": "suporte2.jpg",
            "telefone": "+55 67 9917-7848",
            "whatsapp": "+55 (67) 9917-7848",
            "email": "pedrocampoz2020@gmail.com",
        },
    ]

    return render_template("suporte.html", equipe=equipe)


@app.template_filter("hora")
def filtro_hora(valor):
    """Exibe TIME do MySQL como HH:MM (24:00 vira '24:00', não '1 day, 0:00:00')."""
    return formatar_hora(valor)


@app.route("/tarefas/lembretes-reserva", methods=["POST"])
def enviar_lembretes_reserva():
    """Endpoint para cron externo; exige token e a migração de notificações."""
    token_configurado = os.getenv("REMINDER_CRON_SECRET", "")
    token_recebido = request.headers.get("Authorization", "")
    if not token_configurado or token_recebido != f"Bearer {token_configurado}":
        return {"erro": "Não autorizado."}, 401

    conexao = None
    cursor = None
    enviados = 0
    falhas = 0
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
            SELECT r.id_reserva
            FROM reserva r
            WHERE r.status = 'Confirmada'
              AND TIMESTAMP(r.data_reserva, r.hora_inicio) >= DATE_ADD(NOW(), INTERVAL 24 HOUR)
              AND TIMESTAMP(r.data_reserva, r.hora_inicio) < DATE_ADD(DATE_ADD(NOW(), INTERVAL 24 HOUR), INTERVAL 15 MINUTE)
        """)
        reservas = cursor.fetchall()

        for item in reservas:
            id_reserva = item["id_reserva"]
            cursor.execute("""
                INSERT INTO notificacao_email_reserva
                    (id_reserva, tipo, status)
                VALUES (%s, 'lembrete_24h', 'pendente')
                ON DUPLICATE KEY UPDATE
                    status = IF(status = 'erro', 'pendente', status)
            """, (id_reserva,))
            conexao.commit()

            # Apenas uma execução do cron pode assumir o envio deste lembrete.
            cursor.execute("""
                UPDATE notificacao_email_reserva
                SET status = 'enviando', erro = NULL
                WHERE id_reserva = %s
                  AND tipo = 'lembrete_24h'
                  AND status = 'pendente'
            """, (id_reserva,))
            assumido = cursor.rowcount == 1
            conexao.commit()
            if not assumido:
                continue

            sucesso = enviar_notificacao_reserva(
                id_reserva, "Lembrete: reserva amanhã",
                "Este é um lembrete de que você tem uma reserva confirmada em aproximadamente 24 horas."
            )
            if sucesso:
                cursor.execute("""
                    UPDATE notificacao_email_reserva
                    SET status = 'enviado', enviado_em = NOW(), erro = NULL
                    WHERE id_reserva = %s AND tipo = 'lembrete_24h'
                """, (id_reserva,))
                enviados += 1
            else:
                cursor.execute("""
                    UPDATE notificacao_email_reserva
                    SET status = 'erro', erro = 'Falha no envio SMTP'
                    WHERE id_reserva = %s AND tipo = 'lembrete_24h'
                """, (id_reserva,))
                falhas += 1
            conexao.commit()

        return {"processadas": len(reservas), "enviados": enviados, "falhas": falhas}, 200
    except Exception:
        if conexao is not None:
            conexao.rollback()
        app.logger.exception("Erro ao processar lembretes de reserva")
        return {"erro": "Falha ao processar lembretes. Verifique os logs."}, 500
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()


@app.route("/perfil", methods=["GET", "POST"])
@login_obrigatorio
def perfil():
    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        if request.method == "POST":
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()

            if not nome or not email:
                flash("Preencha todos os campos.", "warning")
                return redirect(url_for("perfil"))

            if len(nome) > 100 or len(email) > 128 or "@" not in email:
                flash("Confira o nome e o e-mail informados.", "warning")
                return redirect(url_for("perfil"))

            cursor.execute("""
                UPDATE usuario
                SET nome = %s, email = %s
                WHERE id_usuario = %s
            """, (nome, email, session["id_usuario"]))
            conexao.commit()

            session["nome"] = nome
            flash("Perfil atualizado com sucesso!", "success")
            return redirect(url_for("perfil"))

        cursor.execute("""
            SELECT u.id_usuario, u.nome, u.email, p.nome AS nome_perfil
            FROM usuario u
            INNER JOIN perfil p ON p.id_perfil = u.id_perfil
            WHERE u.id_usuario = %s AND u.ativo = 1
        """, (session["id_usuario"],))

        usuario = cursor.fetchone()

        if usuario is None:
            session.clear()
            flash("Usuário não encontrado. Faça login novamente.", "warning")
            return redirect(url_for("login"))

        return render_template("perfil.html", usuario=usuario)

    except IntegrityError:
        if conexao:
            conexao.rollback()
        flash("Este e-mail já está sendo utilizado por outro usuário.", "warning")
        return redirect(url_for("perfil"))

    except Error:
        if conexao:
            conexao.rollback()
        app.logger.exception("Erro ao carregar ou atualizar o perfil")
        flash("Não foi possível acessar seu perfil.", "danger")
        return redirect(url_for("dashboard"))

    finally:
        if cursor:
            cursor.close()
        if conexao and conexao.is_connected():
            conexao.close()


@app.route("/alterar_senha", methods=["GET", "POST"])
@login_obrigatorio
def alterar_senha():
    if request.method == "GET":
        return render_template("alterar_senha.html")

    senha_atual = request.form.get("senha_atual", "")
    nova_senha = request.form.get("nova_senha", "")
    confirmar_senha = request.form.get("confirmar_senha", "")

    if not senha_atual or not nova_senha or not confirmar_senha:
        flash("Preencha todos os campos.", "warning")
        return redirect(url_for("alterar_senha"))

    if len(nova_senha) < 8:
        flash("A nova senha deve ter pelo menos 8 caracteres.", "warning")
        return redirect(url_for("alterar_senha"))

    if nova_senha != confirmar_senha:
        flash("A confirmação da senha não corresponde.", "warning")
        return redirect(url_for("alterar_senha"))

    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
            SELECT senha
            FROM usuario
            WHERE id_usuario = %s AND ativo = 1
        """, (session["id_usuario"],))
        usuario = cursor.fetchone()

        if usuario is None or not check_password_hash(usuario["senha"], senha_atual):
            flash("A senha atual está incorreta.", "danger")
            return redirect(url_for("alterar_senha"))

        senha_hash = generate_password_hash(nova_senha)

        cursor.execute("""
            UPDATE usuario
            SET senha = %s
            WHERE id_usuario = %s
        """, (senha_hash, session["id_usuario"]))

        conexao.commit()
        flash("Senha alterada com sucesso!", "success")
        return redirect(url_for("perfil"))

    except Error:
        if conexao:
            conexao.rollback()
        app.logger.exception("Erro ao alterar senha")
        flash("Não foi possível alterar a senha.", "danger")
        return redirect(url_for("alterar_senha"))

    finally:
        if cursor:
            cursor.close()
        if conexao and conexao.is_connected():
            conexao.close()



if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
