"""Envío de correo (recuperación de contraseña). Se ejecuta desde la cola, nunca en la petición."""

import asyncio
import smtplib
from email.message import EmailMessage

from sigat_api.compartido.errores import ReglaNegocio
from sigat_api.config import obtener_configuracion


async def enviar(destinatario: str, asunto: str, cuerpo_texto: str) -> None:
    cfg = obtener_configuracion()
    if not cfg.smtp_host or not cfg.smtp_remitente:
        raise ReglaNegocio(
            "El envío de correo no está configurado (SIGAT_SMTP_HOST / SIGAT_SMTP_REMITENTE).",
            codigo="SMTP_NO_CONFIGURADO",
        )
    mensaje = EmailMessage()
    mensaje["From"] = cfg.smtp_remitente
    mensaje["To"] = destinatario
    mensaje["Subject"] = asunto
    mensaje.set_content(cuerpo_texto)

    def _enviar() -> None:
        with smtplib.SMTP(cfg.smtp_host or "", cfg.smtp_puerto, timeout=15) as smtp:
            smtp.ehlo()
            if cfg.smtp_puerto != 25:
                smtp.starttls()
                smtp.ehlo()
            if cfg.smtp_usuario and cfg.smtp_clave:
                smtp.login(cfg.smtp_usuario, cfg.smtp_clave.get_secret_value())
            smtp.send_message(mensaje)

    await asyncio.to_thread(_enviar)
