"""Email the daily reports through Gmail SMTP (needs an app password, not your normal password)."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from pathlib import Path

log = logging.getLogger("agent.email")


def send_report(cfg, subject: str, body: str, attachments: list[Path]) -> bool:
    user, pwd, to = cfg.env("GMAIL_ADDRESS"), cfg.env("GMAIL_APP_PASSWORD"), cfg.env("REPORT_TO") or cfg.env("GMAIL_ADDRESS")
    if not (user and pwd and to):
        log.warning("email skipped: set GMAIL_ADDRESS, GMAIL_APP_PASSWORD and REPORT_TO in .env")
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, to, subject
    msg.set_content(body)
    for p in attachments:
        if p and Path(p).exists():
            ctype = "vnd.openxmlformats-officedocument." + ("spreadsheetml.sheet" if str(p).endswith("xlsx") else "wordprocessingml.document")
            msg.add_attachment(Path(p).read_bytes(), maintype="application", subtype=ctype, filename=Path(p).name)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(user, pwd)
            smtp.send_message(msg)
        log.info("report emailed to %s", to)
        return True
    except Exception as exc:
        log.error("email failed: %s", exc)
        return False
