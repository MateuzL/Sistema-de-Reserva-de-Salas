import os
from flask import Flask
from flask import (request, render_template, redirect, flash, url_for, session)
from datetime import date, datetime
from mysql.connector import Error
import mysql.connector
from mysql.connector import IntegrityError
from dotenv import load_dotenv
from werkzeug.security import (check_password_hash, generate_password_hash)
from functools import wraps
from datetime import timedelta
from zoneinfo import ZoneInfo
from email_service import enviar_email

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
            #Verificar se o usuario está autenticado
            if "id_usuario" not in session:
                flash("Realize o login para continuar.", "warning")
                return redirect(url_for("login"))
            #Recupera o perfil do usuário
            perfil_usuario = session.get("id_perfil")
            #Verifica se o perfil possui permissão
            if perfil_usuario not in perfis_permitidos:
                flash("Você não possui permissão para acessar esta página.", "danger")
                return redirect(url_for("dashboard"))
            return funcao(*args, **kwargs)
        return verificar_perfil
    return decorador

def conectar_banco():
#ABRE A CONEXAO COM MYSQL USANDO O ARQUIVO .ENV
    return mysql.connector.connect(
        host=os.getenv("DB_HOST"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME"),
        port=int(os.getenv("DB_PORT", "3306"))
    )


def enviar_notificacao(destinatario, assunto, mensagem):
    """Envia e-mail sem desfazer uma operação já confirmada no banco."""
    if not destinatario:
        app.logger.warning("Notificação não enviada: usuário sem e-mail cadastrado.")
        return False
    try:
        return enviar_email(destinatario, assunto, mensagem)
    except Exception:
        app.logger.exception("Falha ao enviar notificação para %s", destinatario)
        return False


def formatar_dados_reserva(nome_sala, data_reserva, hora_inicio, hora_fim, finalidade=None):
    data_formatada = data_reserva.strftime("%d/%m/%Y") if hasattr(data_reserva, "strftime") else str(data_reserva)
    dados = (
        f"Sala: {nome_sala}\n"
        f"Data: {data_formatada}\n"
        f"Horário: {formatar_hora(hora_inicio)} às {formatar_hora(hora_fim)}"
    )
    if finalidade:
        dados += f"\nFinalidade: {finalidade}"
    return dados


def buscar_dados_reserva_email(cursor, id_reserva):
    cursor.execute("""
        SELECT u.nome, u.email, s.nome AS nome_sala,
               r.data_reserva, r.hora_inicio, r.hora_fim, r.finalidade
        FROM reserva r
        INNER JOIN usuario u ON u.id_usuario = r.id_usuario
        INNER JOIN sala s ON s.id_sala = r.id_sala
        WHERE r.id_reserva = %s
    """, (id_reserva,))
    return cursor.fetchone()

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
        return render_template('erro.html', mensagem="Não foi possivel consultar as salas"), 500
    finally:
        if cursor: cursor.close()
        if conexao and conexao.is_connected(): conexao.close()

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
            return render_template("reservar.html", salas=salas, hoje=date.today().isoformat())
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
        hora_inicio = datetime.strptime(
            request.form["hora_inicio"], "%H:%M"
        ).time()
        hora_fim = datetime.strptime(
            request.form["hora_fim"], "%H:%M"
        ).time()
        finalidade = request.form["finalidade"].strip()

    except (KeyError, ValueError):
        flash("Preencha os campos com dados válidos.", "danger")
        return redirect("/reservar")

    if hora_inicio >= hora_fim:
        flash("Horário final deve ser maior que o inicial", "danger")
        return redirect ("/reservar")

    if data_reserva < date.today():
        flash("A data não pode estar no passado.", "danger")
        return redirect(url_for("reservar"))

    if data_reserva == date.today():
        horario_inicio_reserva = datetime.combine(data_reserva, hora_inicio)
        if horario_inicio_reserva <= datetime.now():
            flash("Não é possível reservar um horário que já passou.", "danger")
            return redirect(url_for("reservar"))

    if not finalidade or len(finalidade) > 200:
        flash("A finalidade deve ter entre 1 e 200 caracteres.", "danger")
        return redirect("/reservar")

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
        id_nova_reserva = cursor.lastrowid
        dados_email = buscar_dados_reserva_email(cursor, id_nova_reserva)
        conexao.commit()
        if dados_email:
            detalhes = formatar_dados_reserva(
                dados_email["nome_sala"], dados_email["data_reserva"],
                dados_email["hora_inicio"], dados_email["hora_fim"], dados_email["finalidade"]
            )
            enviar_notificacao(
                dados_email["email"],
                "Reserva confirmada - Sistema de Gestão de Salas",
                f"Olá, {dados_email['nome']}!\n\nSua reserva foi confirmada.\n\n{detalhes}\n\nAgradecemos por utilizar o sistema."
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

        cursor.execute("""
                SELECT id_usuario, nome, email, senha, id_perfil
                FROM usuario
                WHERE email = %s
                AND ativo = 1""", (email,))

        usuario = cursor.fetchone()

        if not usuario or not check_password_hash(
            usuario["senha"], senha
        ):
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

        cursor.execute("""
                SELECT r.id_reserva, s.nome AS nome_sala,
                r.data_reserva, r.hora_inicio, r.hora_fim,
                r.finalidade, r.status 
                FROM reserva AS r
                INNER JOIN sala AS s ON r.id_sala = s.id_sala
                WHERE r.id_usuario = %s
                ORDER BY 
                r.data_reserva DESC,
                r.hora_inicio DESC""", (id_usuario,))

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

            return render_template("editar_reserva.html", reserva=reserva, salas=salas)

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
            inicio_obj = datetime.strptime(hora_inicio, "%H:%M").time()
            fim_obj = datetime.strptime(hora_fim, "%H:%M").time()
        except ValueError:
            flash("Data ou horário inválido.", "danger")
            return redirect(request.url)
        if data_obj < date.today():
            flash("Não é permitido reservar datas passadas.", "warning")
            return redirect(request.url)

        if data_obj == date.today():
            horario_inicio_reserva = datetime.combine(data_obj, inicio_obj)
            if horario_inicio_reserva <= datetime.now():
                flash("Não é possível editar para um horário que já passou.", "danger")
                return redirect(request.url)

        if inicio_obj >= fim_obj:
            flash("A hora inicial deve ser menor que a final.", "warning")
            return redirect(request.url)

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
        dados_email = buscar_dados_reserva_email(cursor, id_reserva)
        conexao.commit()
        if dados_email:
            detalhes = formatar_dados_reserva(
                dados_email["nome_sala"], dados_email["data_reserva"],
                dados_email["hora_inicio"], dados_email["hora_fim"], dados_email["finalidade"]
            )
            enviar_notificacao(
                dados_email["email"],
                "Reserva alterada - Sistema de Gestão de Salas",
                f"Olá, {dados_email['nome']}!\n\nSua reserva foi alterada. Confira os novos dados:\n\n{detalhes}"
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
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
                SELECT r.data_reserva, r.hora_inicio, r.hora_fim, r.finalidade,
                       u.nome, u.email, s.nome AS nome_sala
                FROM reserva r
                INNER JOIN usuario u ON u.id_usuario = r.id_usuario
                INNER JOIN sala s ON s.id_sala = r.id_sala
                WHERE r.id_reserva = %s
                  AND r.id_usuario = %s
                  AND r.status = 'Confirmada'
                FOR UPDATE
                """, (id_reserva, id_usuario))
        reserva = cursor.fetchone()

        if reserva is None:
            conexao.rollback()
            flash("Reserva não encontrada ou já cancelada.", "warning")
            return redirect(url_for("minhas_reservas"))

        hora_inicio_reserva = formatar_hora(reserva["hora_inicio"])
        inicio_evento = datetime.combine(
            reserva["data_reserva"],
            datetime.strptime(hora_inicio_reserva, "%H:%M").time()
        )
        if inicio_evento <= datetime.now():
            conexao.rollback()
            flash("Não é possível cancelar uma reserva após o início do acontecimento.", "warning")
            return redirect(url_for("minhas_reservas"))

        cursor.execute("""
                UPDATE reserva
                SET status = 'Cancelada'
                WHERE id_reserva = %s
                  AND id_usuario = %s
                  AND status = 'Confirmada'
                """, (id_reserva, id_usuario))
        if cursor.rowcount == 0:
            conexao.rollback()

            flash("Reserva não encontrada", "warning")

            return redirect( url_for("minhas_reservas"))

        conexao.commit()
        detalhes = formatar_dados_reserva(
            reserva["nome_sala"], reserva["data_reserva"],
            reserva["hora_inicio"], reserva["hora_fim"], reserva["finalidade"]
        )
        enviar_notificacao(
            reserva["email"],
            "Reserva cancelada - Sistema de Gestão de Salas",
            f"Olá, {reserva['nome']}!\n\nSua reserva foi cancelada.\n\n{detalhes}"
        )

        flash("Reserva cancelada com sucesso!", "success")
        return redirect( url_for("minhas_reservas"))

    except Exception:
        if conexao is not None:
            conexao.rollback()
            app.logger.exception("Erro ao cancelar a reserva")
            flash("Não foi possivel cancelar a reserva", "danger")
            return redirect( url_for("minhas_reservas"))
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
        cursor.execute(f"""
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
                """, parametros)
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
                flash("Informe um e-mail válido.","warning")
                return redirect(request.url)
            if id_perfil not in [
                p["id_perfil"] for p in perfis
            ]:
                flash("Perfil inválido", "warning")
                return redirect(request.url)
            if len(senha) < 8:
                flash("A senha deve possui pelo menos 8 caracteres.", "warning")
                return redirect(request.url)
            senha_hash = generate_password_hash(senha)

            cursor.execute("""
                    INSERT INTO usuario
                        (id_perfil, nome, email, senha, ativo)
                    VALUES
                        (%s, %s, %s, %s, 1)
                    """, (id_perfil, nome, email, senha_hash))
            conexao.commit()
            enviar_notificacao(
                email,
                "Bem-vindo(a) ao Sistema de Gestão de Salas",
                f"Olá, {nome}!\n\nSua conta foi cadastrada com sucesso. Você já pode acessar o sistema com seu e-mail e a senha definida no cadastro.\n\nPor segurança, nunca compartilhe sua senha."
            )
            flash("Usuário cadastrado com sucesso!","success")
            return redirect(url_for("listar_usuarios"))
        return render_template("cadastrar_usuario.html", perfis=perfis)

    except IntegrityError as erro:
        conexao.rollback()
        if erro.errno == 1062:
            flash("este e-mail já está cadastrado.","warning")
        else:
            app.logger.exception("Erro de integridade")
            flash("Não foi possivel cadastrar.","danger")
        return redirect(request.url)
    finally:
        cursor.close()
        conexao.close()


@app.route("/usuarios/<int:id_usuario>/editar",
           methods=["GET", "POST"])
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
        cursor.execute("""
            SELECT id_usuario, nome, email,
                   id_perfil, ativo
            FROM usuario
            WHERE id_usuario = %s
        """, (id_usuario,))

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

            email = request.form.get(
                "email", ""
            ).strip().lower()

            id_perfil = request.form.get(
                "id_perfil", type=int
            )

            if not all([nome, email, id_perfil]):

                flash("Preencha todos os campos.", "warning")

                return redirect(request.url)

            if len(nome) > 100 or len(email) > 120:

                flash("Nome ou e-mail muito longo.", "warning")

                return redirect(request.url)

            if "@" not in email:

                flash("Informe um e-mail válido.", "warning")

                return redirect(request.url)

            if id_perfil not in [
                p["id_perfil"] for p in perfis
            ]:

                flash("Perfil inválido.", "warning")

                return redirect(request.url)

            # Impede alteração do próprio perfil
            if (
                id_usuario == session["id_usuario"]
                and id_perfil != SUPERUSUARIO
            ):

                flash(
                    "Você não pode remover seu próprio perfil.",
                    "warning"
                )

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

                    flash(
                        "Mantenha pelo menos um Super Usuário ativo.",
                        "warning"
                    )

                    return redirect(request.url)

            # ATENÇÃO: UPDATE FORA DO IF ANTERIOR
            cursor.execute("""
                UPDATE usuario
                SET nome = %s,
                    email = %s,
                    id_perfil = %s
                WHERE id_usuario = %s
            """, (
                nome,
                email,
                id_perfil,
                id_usuario
            ))

            conexao.commit()

            if id_usuario == session["id_usuario"]:

                session["nome"] = nome

            flash(
                "Usuário atualizado com sucesso!",
                "success"
            )

            return redirect(url_for("listar_usuarios"))

        # Retorno para requisição GET
        return render_template(
            "editar_usuario.html",
            usuario=usuario,
            perfis=perfis
        )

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

        cursor.execute("""
                SELECT ativo, id_perfil, nome, email
                FROM usuario
                WHERE id_usuario = %s
                FOR UPDATE
                """, (id_usuario,))
        usuario = cursor.fetchone()

        if usuario is None:
            conexao.rollback()
            flash("Usuário não encontrado.", "danger")
            return redirect(url_for("listar_usuarios"))

        novo_status = 0 if usuario["ativo"] == 1 else 1

        if novo_status == 0 and usuario["id_perfil"] == SUPERUSUARIO:
            cursor.execute("""
                    SELECT COUNT(*) AS total
                    FROM usuario
                    WHERE id_perfil = %s AND ativo = 1
                    """, (SUPERUSUARIO,))
            if cursor.fetchone()["total"] <= 1:
                conexao.rollback()
                flash("Não é possível desativar o último superusuário.", "warning")
                return redirect(url_for("listar_usuarios"))

        cursor.execute("""
                UPDATE usuario
                SET ativo = %s
                WHERE id_usuario = %s
                """, (novo_status, id_usuario))

        reservas_canceladas = 0
        if novo_status == 0:
            # Cancela apenas reservas confirmadas cujo início ainda está no futuro.
            cursor.execute("""
                    UPDATE reserva
                    SET status = 'Cancelada'
                    WHERE id_usuario = %s
                      AND status = 'Confirmada'
                      AND (
                          data_reserva > CURDATE()
                          OR (data_reserva = CURDATE() AND hora_inicio > CURTIME())
                      )
                    """, (id_usuario,))
            reservas_canceladas = cursor.rowcount

        conexao.commit()
        if novo_status == 0:
            enviar_notificacao(
                usuario["email"],
                "Conta desativada - Sistema de Gestão de Salas",
                f"Olá, {usuario['nome']}!\n\nSua conta no Sistema de Gestão de Salas foi desativada administrativamente. Caso acredite que isso ocorreu por engano, entre em contato com a administração."
            )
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



@app.route(
    "/usuarios/<int:id_usuario>/senha",
    methods=["GET", "POST"]
)
@perfil_obrigatorio(SUPERUSUARIO)
def redefinir_senha(id_usuario):

    conexao = conectar_banco()

    cursor = conexao.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT id_usuario, nome, email
            FROM usuario
            WHERE id_usuario = %s
        """, (id_usuario,))

        usuario = cursor.fetchone()

        if usuario is None:

            flash("Usuário não encontrado.", "danger")

            return redirect(url_for("listar_usuarios"))

        if request.method == "POST":

            senha = request.form.get("senha", "")

            confirmar = request.form.get(
                "confirmar_senha", ""
            )

            if len(senha) < 8:

                flash(
                    "A senha deve ter pelo menos 8 caracteres.",
                    "warning"
                )

                return redirect(request.url)

            if senha != confirmar:

                flash("As senhas não coincidem.", "warning")

                return redirect(request.url)

            senha_hash = generate_password_hash(senha)

            cursor.execute("""
                UPDATE usuario
                SET senha = %s
                WHERE id_usuario = %s
            """, (
                senha_hash,
                id_usuario
            ))

            conexao.commit()
            enviar_notificacao(
                usuario["email"],
                "Senha alterada - Sistema de Gestão de Salas",
                f"Olá, {usuario['nome']}!\n\nA senha da sua conta foi alterada por um administrador. Se você não reconhece essa alteração, entre em contato imediatamente com a administração."
            )

            flash(
                "Senha redefinida com sucesso!",
                "success"
            )

            return redirect(url_for("listar_usuarios"))

        return render_template(
            "redefinir_senha.html",
            usuario=usuario
        )

    finally:

        cursor.close()
        conexao.close()


@app.route("/tarefas/enviar-lembretes", methods=["GET"])
def enviar_lembretes_reservas():
    """Endpoint protegido para o agendador diário da Vercel."""
    token = os.getenv("CRON_SECRET", "")
    authorization = request.headers.get("Authorization", "")
    if not token or authorization != f"Bearer {token}":
        return {"erro": "Não autorizado"}, 401

    conexao = None
    cursor = None
    enviados = 0
    falhas = 0
    try:
        amanha = datetime.now(ZoneInfo("America/Campo_Grande")).date() + timedelta(days=1)
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
            SELECT r.id_reserva, u.nome, u.email, s.nome AS nome_sala,
                   r.data_reserva, r.hora_inicio, r.hora_fim, r.finalidade
            FROM reserva r
            INNER JOIN usuario u ON u.id_usuario = r.id_usuario
            INNER JOIN sala s ON s.id_sala = r.id_sala
            WHERE r.status = 'Confirmada'
              AND r.data_reserva = %s
        """, (amanha,))
        reservas = cursor.fetchall()

        for reserva in reservas:
            chave = f"lembrete-reserva-{reserva['id_reserva']}"
            cursor.execute("""
                INSERT IGNORE INTO notificacao_email (chave_unica, status, criado_em)
                VALUES (%s, 'processando', NOW())
            """, (chave,))
            if cursor.rowcount == 0:
                cursor.execute("SELECT status FROM notificacao_email WHERE chave_unica = %s", (chave,))
                registro = cursor.fetchone()
                if registro and registro["status"] == "enviado":
                    continue
                cursor.execute("UPDATE notificacao_email SET status = 'processando' WHERE chave_unica = %s", (chave,))
            conexao.commit()

            detalhes = formatar_dados_reserva(
                reserva["nome_sala"], reserva["data_reserva"],
                reserva["hora_inicio"], reserva["hora_fim"], reserva["finalidade"]
            )
            ok = enviar_notificacao(
                reserva["email"],
                "Lembrete: sua reserva é amanhã",
                f"Olá, {reserva['nome']}!\n\nEste é um lembrete de que você possui uma reserva para amanhã.\n\n{detalhes}\n\nAté lá!"
            )
            cursor.execute("""
                UPDATE notificacao_email
                SET status = %s, enviado_em = %s
                WHERE chave_unica = %s
            """, ("enviado" if ok else "falha",
                  datetime.now(ZoneInfo("America/Campo_Grande")) if ok else None,
                  chave))
            conexao.commit()
            if ok:
                enviados += 1
            else:
                falhas += 1
        return {"data_referencia": str(amanha), "enviados": enviados, "falhas": falhas}
    except Exception:
        if conexao is not None:
            conexao.rollback()
        app.logger.exception("Erro ao processar lembretes de reserva")
        return {"erro": "Falha ao processar lembretes"}, 500
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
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

        cursor.execute("""
            SELECT ativo, id_perfil, nome
            FROM usuario
            WHERE id_usuario = %s
        """, (id_usuario,))

        usuario = cursor.fetchone()

        if usuario is None or usuario["ativo"] == 0:

            session.clear()

            flash(
                "Sua conta está desativada ou indisponível.",
                "warning"
            )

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

        return render_template(
            "gerenciar_salas.html",
            salas=salas
        )

    except Error:

        app.logger.exception("Erro ao consultar salas")

        flash(
            "Não foi possível consultar as salas.",
            "danger"
        )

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

        return render_template("cadastrar_sala.html")

    # Recebe os dados
    nome = request.form.get("nome", "").strip()

    capacidade = request.form.get(
        "capacidade", type=int
    )

    tipo = request.form.get("tipo", "").strip()

    descricao = request.form.get(
        "descricao", ""
    ).strip()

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

        cursor.execute("""
            INSERT INTO sala
            (
                nome,
                capacidade,
                tipo,
                descricao,
                ativa
            )
            VALUES (%s, %s, %s, %s, 1)
        """, (
            nome,
            capacidade,
            tipo,
            descricao
        ))

        conexao.commit()

        flash(
            "Sala cadastrada com sucesso!",
            "success"
        )

        return redirect(url_for("gerenciar_salas"))

    except IntegrityError as erro:

        if conexao is not None:
            conexao.rollback()

        if erro.errno == 1062:

            flash(
                "Já existe uma sala com esse nome.",
                "warning"
            )

        else:

            app.logger.exception("Erro de integridade")

            flash("Dados inválidos.", "danger")

        return redirect(request.url)

    except Error:

        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao cadastrar sala")

        flash(
            "Não foi possível cadastrar a sala.",
            "danger"
        )

        return redirect(request.url)

    finally:

        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()


# ==========================================
# EDITAR SALA
# ==========================================

@app.route("/salas/<int:id_sala>/editar",
           methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def editar_sala(id_sala):

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        cursor = conexao.cursor(dictionary=True)

        # Busca a sala
        cursor.execute("""
            SELECT *
            FROM sala
            WHERE id_sala = %s
        """, (id_sala,))

        sala = cursor.fetchone()

        if sala is None:

            flash("Sala não encontrada.", "danger")

            return redirect(url_for("gerenciar_salas"))

        # Exibe o formulário
        if request.method == "GET":

            return render_template(
                "editar_sala.html",
                sala=sala
            )

        # Recebe os dados alterados
        nome = request.form.get("nome", "").strip()

        capacidade = request.form.get(
            "capacidade", type=int
        )

        tipo = request.form.get("tipo", "").strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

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
        cursor.execute("""
            UPDATE sala
            SET nome = %s,
                capacidade = %s,
                tipo = %s,
                descricao = %s
            WHERE id_sala = %s
        """, (
            nome,
            capacidade,
            tipo,
            descricao,
            id_sala
        ))

        conexao.commit()

        flash(
            "Sala atualizada com sucesso!",
            "success"
        )

        return redirect(url_for("gerenciar_salas"))

    except IntegrityError as erro:

        if conexao is not None:
            conexao.rollback()

        if erro.errno == 1062:

            flash(
                "Já existe uma sala com esse nome.",
                "warning"
            )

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

@app.route("/salas/<int:id_sala>/status",
           methods=["POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def alterar_status_sala(id_sala):

    conexao = None
    cursor = None

    try:

        conexao = conectar_banco()

        conexao.start_transaction()

        cursor = conexao.cursor(dictionary=True)

        # Bloqueia o registro durante a operação
        cursor.execute("""
            SELECT id_sala, ativa
            FROM sala
            WHERE id_sala = %s
            FOR UPDATE
        """, (id_sala,))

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

            cursor.execute("""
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
            """, (id_sala,))

            resultado = cursor.fetchone()

            if resultado["total"] > 0:

                conexao.rollback()

                flash(
                    "Esta sala possui reservas pendentes.",
                    "warning"
                )

                return redirect(
                    url_for("gerenciar_salas")
                )

        # Atualiza o status
        cursor.execute("""
            UPDATE sala
            SET ativa = %s
            WHERE id_sala = %s
        """, (
            novo_status,
            id_sala
        ))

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

        flash(
            "Não foi possível alterar o status.",
            "danger"
        )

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
            "email": "wander.flores@ms.senac.br"
        },
        {
            "nome": "Nome do responsável 2",
            "cargo": "Suporte Operacional",
            "descricao": "Responsável pelo atendimento e orientação aos usuários.",
            "foto": "suporte2.jpg",
            "telefone": "(67) 9XXXX-XXXX",
            "whatsapp": "",
            "email": ""
        }
    ]

    return render_template(
        "suporte.html",
        equipe=equipe
    )

if __name__ == "__main__":
    app.run(debug=os.getenv('FLASK_DEBUG') == '1')