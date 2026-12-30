import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("datahub.mail")


def send_verification(to: str, link: str) -> bool:
    """Returns True if an email was sent. Without SMTP settings nothing is sent."""
    hours = get_settings().verify_link_hours
    return send([to], "Set up your DataHub account",
                f"An administrator created a DataHub account for you.\n\n"
                f"Open this link to confirm your email and choose a password "
                f"(valid for {hours} hours):\n\n{link}\n") == 1


def send(recipients: list[str], subject: str, text: str) -> int:
    """Sends the same message to each person separately, so nobody sees who else got it.
    Returns how many were sent. A mail problem is logged and never breaks what the person was doing."""
    s = get_settings()
    if not s.smtp_host or not recipients:
        return 0
    sent = 0
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            for to in recipients:
                msg = EmailMessage()
                msg["Subject"] = " ".join(subject.split())  # names are typed by people; a header is one line
                msg["From"], msg["To"] = s.smtp_from or s.smtp_user, to
                msg.set_content(text)
                try:
                    smtp.send_message(msg)
                    sent += 1
                except smtplib.SMTPRecipientsRefused as exc:
                    log.error("could not send email to one recipient: %s", exc)
    except Exception as exc:
        log.error("could not send email: %s", exc)
    return sent
