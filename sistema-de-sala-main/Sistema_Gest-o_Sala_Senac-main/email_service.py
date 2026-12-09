import json
import os
import urllib.error
import urllib.request


def enviar_email(destinatario, assunto, corpo):
    """Envia e-mail pela API HTTPS do Brevo, compatível com hospedagem serverless."""
    api_key = os.getenv("BREVO_API_KEY")
    remetente = os.getenv("MAIL_DEFAULT_SENDER")
    nome_remetente = os.getenv("MAIL_SENDER_NAME", "Sistema de Gestão de Salas")
    if not api_key or not remetente:
        raise RuntimeError("Configure BREVO_API_KEY e MAIL_DEFAULT_SENDER nas variáveis de ambiente.")
    payload = {
        "sender": {"name": nome_remetente, "email": remetente},
        "to": [{"email": destinatario}],
        "subject": assunto,
        "textContent": corpo,
    }
    requisicao = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"accept": "application/json", "api-key": api_key, "content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(requisicao, timeout=20) as resposta:
            return resposta.status in (200, 201, 202)
    except urllib.error.HTTPError as erro:
        detalhe = erro.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Brevo recusou o envio (HTTP {erro.code}): {detalhe}") from erro
