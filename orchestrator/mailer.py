"""Lightweight SMTP mailer (zero external dependencies) for GitHub Actions & standalone runs."""

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional


def send_email_smtp(
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str,
    sender: Optional[str] = None,
) -> bool:
    """Sends an HTML + plain-text email via SMTP using env vars.

    Required env vars:
      SMTP_USER (e.g. you@gmail.com)
      SMTP_PASS (Gmail App Password or SMTP password)
    Optional env vars:
      SMTP_HOST (default: smtp.gmail.com)
      SMTP_PORT (default: 587)
    """
    smtp_user = (sender or os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASS") or "").strip()
    smtp_host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int((os.environ.get("SMTP_PORT") or "587").strip())

    if not smtp_user or not smtp_pass:
        print("[mailer] SMTP_USER or SMTP_PASS is not set; skipping email send.")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = recipient

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, [recipient], msg.as_string())

    print(f"[mailer] Sent email to {recipient}: {subject}")
    return True
