import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("datahub.mail")


def send_verification(to: str, link: str) -> bool:
    """Returns True if an email was sent. Without SMTP settings nothing is sent."""
    s = get_settings()
    if not s.smtp_host:
        return False
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = "Set up your DataHub account", s.smtp_from or s.smtp_user, to
    msg.set_content(f"An administrator created a DataHub account for you.\n\n"
                    f"Open this link to confirm your email and choose a password "
                    f"(valid for {s.verify_link_hours} hours):\n\n{link}\n")
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return True
    except Exception as exc:
        log.error("could not send verification email: %s", exc)
        return False
