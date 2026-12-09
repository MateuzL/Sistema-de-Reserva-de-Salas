"""Envio de notificações por e-mail usando SMTP (Brevo)."""
import logging
import os
import smtplib
from email.message import EmailMessage
from html import escape

logger = logging.getLogger(__name__)


def enviar_email(destinatario, assunto, texto, html=None):
    """Envia uma mensagem sem interromper a operação principal em caso de falha."""
    servidor = os.getenv("BREVO_SMTP_SERVER", "smtp-relay.brevo.com")
    porta_configurada = os.getenv("BREVO_SMTP_PORT", "587")
    login = os.getenv("BREVO_SMTP_LOGIN", "")
    senha = os.getenv("BREVO_SMTP_KEY", "")
    remetente = os.getenv("EMAIL_FROM", "")
    nome_remetente = os.getenv("EMAIL_FROM_NAME", "Senac Reserva")

    if not all((login, senha, remetente, destinatario)):
        logger.warning("E-mail não enviado: configurações SMTP ou destinatário ausentes.")
        return False

    mensagem = EmailMessage()
    mensagem["Subject"] = assunto
    mensagem["From"] = f"{nome_remetente} <{remetente}>"
    mensagem["To"] = destinatario
    mensagem.set_content(texto)
    if html:
        mensagem.add_alternative(html, subtype="html")

    try:
        porta = int(porta_configurada)
        with smtplib.SMTP(servidor, porta, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(login, senha)
            smtp.send_message(mensagem)
        return True
    except Exception:
        logger.exception("Falha ao enviar e-mail para %s", destinatario)
        return False


def email_notificacao(titulo, saudacao, mensagem, detalhes=None):
    """Monta versões em texto e HTML para uma notificação."""
    detalhes = detalhes or []
    linhas = [saudacao, "", mensagem]
    linhas.extend(f"- {rotulo}: {valor}" for rotulo, valor in detalhes)
    texto = "\n".join(linhas) + "\n\nSenac Reserva"
    itens_html = "".join(
        f"<li><strong>{escape(str(rotulo))}:</strong> {escape(str(valor))}</li>"
        for rotulo, valor in detalhes
    )
    html = (
        '<div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;'
        'color:#243247;line-height:1.6">'
        f'<h2>{escape(titulo)}</h2><p>{escape(saudacao)}</p>'
        f'<p>{escape(mensagem)}</p><ul>{itens_html}</ul>'
        '<p>Atenciosamente,<br><strong>Senac Reserva</strong></p></div>'
    )
    return texto, html
