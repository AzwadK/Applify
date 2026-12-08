import asyncio
import smtplib
from email.message import EmailMessage

from app.models import UserSettings
from app.security import decrypt_secret


class EmailSendError(Exception):
    pass


def _send_sync(
    host: str,
    port: int,
    use_tls: bool,
    username: str,
    password: str,
    from_header: str,
    to_email: str,
    subject: str,
    body: str,
    pdf_bytes: bytes | None,
    pdf_filename: str | None,
) -> None:
    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    if pdf_bytes:
        msg.add_attachment(
            pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=pdf_filename or "CV.pdf",
        )
    try:
        if port == 465 and not use_tls:
            with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
                if username:
                    smtp.login(username, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                smtp.ehlo()
                if use_tls:
                    smtp.starttls()
                    smtp.ehlo()
                if username:
                    smtp.login(username, password)
                smtp.send_message(msg)
    except Exception as exc:
        raise EmailSendError(f"SMTP error: {exc}") from exc


async def send_application_email(
    settings_row: UserSettings,
    secret_key: str,
    to_email: str,
    subject: str,
    body: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str | None = None,
) -> None:
    if not settings_row.smtp_host or not settings_row.smtp_from_email:
        raise EmailSendError("SMTP is not configured yet. Set up email in Connections & Settings.")
    password = decrypt_secret(settings_row.smtp_encrypted_password or "", secret_key)
    from_name = (settings_row.smtp_from_name or "").strip()
    from_header = f"{from_name} <{settings_row.smtp_from_email}>" if from_name else settings_row.smtp_from_email
    await asyncio.to_thread(
        _send_sync,
        settings_row.smtp_host.strip(),
        int(settings_row.smtp_port or 587),
        bool(settings_row.smtp_use_tls),
        (settings_row.smtp_username or "").strip(),
        password,
        from_header,
        to_email.strip(),
        subject.strip(),
        body,
        pdf_bytes,
        pdf_filename,
    )
