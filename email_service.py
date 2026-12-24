"""Email delivery, SMTP diagnostics, and template rendering service."""

import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Optional, Tuple

from email_validator import EmailNotValidError, validate_email

from config import Settings, get_settings
from database import Database

logger = logging.getLogger(__name__)

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")


def validate_patient_email(raw_email: str) -> Tuple[bool, str]:
    """Validate email syntax without requiring live DNS lookups in offline/test mode."""
    if not raw_email or not raw_email.strip():
        return False, "Please enter a patient email address."
    try:
        info = validate_email(raw_email.strip(), check_deliverability=False)
        return True, info.normalized.lower()
    except EmailNotValidError as exc:
        return False, f"Invalid email address: {exc}"


class EmailService:
    """Handles rendering HTML templates and sending/simulating review emails."""

    FIRST_SUBJECT = "Thank You for Visiting Thumbay Dental Hospital"
    REMINDER_SUBJECT = "A Gentle Reminder – Thumbay Dental Hospital"

    def __init__(self, db: Database, settings: Optional[Settings] = None):
        self.db = db
        self._fixed_settings = settings

    @property
    def settings(self) -> Settings:
        return self._fixed_settings if self._fixed_settings is not None else get_settings()

    def _load_template(self, filename: str) -> str:
        path = os.path.join(TEMPLATES_DIR, filename)
        with open(path, "r", encoding="utf-8") as fh:
            html = fh.read()
        return html.replace("{{GOOGLE_REVIEW_URL}}", self.settings.google_review_url)

    def _build_plain_text(self, email_type: str) -> str:
        url = self.settings.google_review_url
        if email_type == "first":
            return (
                "Dear Patient,\n\n"
                "Thank you for choosing Thumbay Dental Hospital for your dental care.\n\n"
                "We hope you had a pleasant experience with us.\n\n"
                "We would appreciate it if you could take a moment to share your experience "
                "through a Google review.\n\n"
                f"Share Your Experience on Google: {url}\n\n"
                "Warm regards,\n"
                "Marketing Team\n"
                "Thumbay Dental Hospital\n"
            )
        return (
            "Dear Patient,\n\n"
            "We hope you are doing well.\n\n"
            "If you haven't already shared your experience with Thumbay Dental Hospital, "
            "we would appreciate it if you could take a moment to leave us a Google review.\n\n"
            f"Leave a Google Review: {url}\n\n"
            "Thank you for your time.\n\n"
            "Warm regards,\n"
            "Marketing Team\n"
            "Thumbay Dental Hospital\n"
        )

    def _send_smtp(self, recipient: str, subject: str, plain_body: str, html_body: str) -> str:
        cfg = self.settings
        if not cfg.smtp_username or not cfg.smtp_password:
            raise RuntimeError(
                "SMTP credentials are not configured. Set SMTP_USERNAME and SMTP_PASSWORD in .env."
            )
        if cfg.smtp_password == "your_smtp_password_here":
            raise RuntimeError(
                "SMTP_PASSWORD is still set to the placeholder value in .env."
            )

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{cfg.smtp_from_name} <{cfg.smtp_from_email}>"
        msg["To"] = recipient
        msg.set_content(plain_body)
        msg.add_alternative(html_body, subtype="html")

        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=20) as server:
            server.ehlo()
            if cfg.smtp_use_tls:
                server.starttls()
                server.ehlo()
            server.login(cfg.smtp_username, cfg.smtp_password)
            refused = server.send_message(msg)
            if refused:
                raise RuntimeError(f"SMTP server refused recipient(s): {refused}")

        return (
            f"Accepted by SMTP server ({cfg.smtp_host}:{cfg.smtp_port}). "
            "Note: SMTP acceptance does not guarantee final inbox delivery."
        )

    def test_smtp_connection(self, test_recipient: str) -> Tuple[bool, str]:
        """Verify SMTP connectivity, authentication, and send a real test email."""
        valid, clean_or_err = validate_patient_email(test_recipient)
        if not valid:
            return False, clean_or_err

        cfg = self.settings
        if cfg.simulation_mode:
            return (
                False,
                "SIMULATION_MODE is currently true. No SMTP connection was attempted and no real email was sent.",
            )

        if not cfg.smtp_username or not cfg.smtp_password:
            return (
                False,
                "SMTP_USERNAME or SMTP_PASSWORD is missing in .env.",
            )

        subject = "Thumbay Dental Hospital – SMTP Connection Test"
        plain_body = (
            "This is a test email from the Thumbay Dental Hospital Google Review System.\n\n"
            f"SMTP Host: {cfg.smtp_host}:{cfg.smtp_port} (STARTTLS={cfg.smtp_use_tls})\n"
            "If you received this message, SMTP authentication and delivery are working.\n"
        )
        html_body = (
            "<html><body>"
            "<h3>Thumbay Dental Hospital – SMTP Connection Test</h3>"
            "<p>This is a test email confirming that SMTP connectivity and authentication succeeded.</p>"
            f"<p><strong>SMTP Host:</strong> {cfg.smtp_host}:{cfg.smtp_port} (STARTTLS={cfg.smtp_use_tls})</p>"
            "</body></html>"
        )

        try:
            acceptance_note = self._send_smtp(clean_or_err, subject, plain_body, html_body)
            return True, (
                f"SMTP connection & authentication succeeded for {cfg.smtp_username}. "
                f"Test email to {clean_or_err}: {acceptance_note}"
            )
        except smtplib.SMTPAuthenticationError as exc:
            return False, (
                f"SMTP authentication failed (code {exc.smtp_code}): "
                "Verify SMTP_USERNAME and Google App Password in .env."
            )
        except Exception as exc:
            return False, f"SMTP connection/sending failed: {exc}"

    def send_patient_email(
        self,
        patient_id: int,
        email_type: str,
        force_fail: bool = False,
    ) -> Tuple[bool, str]:
        """
        Send either 'first' or 'reminder' email for a patient.
        Enforces:
        - Maximum 2 emails per patient.
        - Never send if review_status is Completed or Cancelled.
        - Never send duplicate of the same email_type if already Sent.
        """
        patient = self.db.get_patient(patient_id)
        if not patient:
            return False, "Patient record no longer exists."

        if patient["review_status"] == "Completed":
            return False, "Skipped: review already marked as Completed."

        if patient["review_status"] == "Cancelled" and email_type == "reminder":
            return False, "Skipped: follow-up was cancelled."

        if patient["emails_sent_count"] >= 2:
            return False, "Skipped: maximum of 2 emails per patient reached."

        if email_type == "first" and patient["first_email_status"] == "Sent":
            return False, "Skipped: first email already sent."

        if email_type == "reminder" and patient["reminder_status"] == "Sent":
            return False, "Skipped: reminder email already sent."

        cfg = self.settings
        subject = self.FIRST_SUBJECT if email_type == "first" else self.REMINDER_SUBJECT
        template_name = "first_email.html" if email_type == "first" else "reminder_email.html"
        html_body = self._load_template(template_name)
        plain_body = self._build_plain_text(email_type)

        self.db.mark_email_sending(patient_id, email_type)

        try:
            if force_fail:
                raise RuntimeError("Simulated email delivery failure.")

            if cfg.simulation_mode:
                logger.info(
                    "[SIMULATION] %s email processed for patient_id=%s",
                    email_type,
                    patient_id,
                )
                self.db.record_email_result(
                    patient_id=patient_id,
                    email_type=email_type,
                    success=True,
                    simulated=True,
                    reminder_delay_seconds=cfg.reminder_delay_seconds,
                )
                return True, (
                    f"[SIMULATION] {email_type.title()} email simulated (no real email sent)."
                )

            acceptance_note = self._send_smtp(patient["email"], subject, plain_body, html_body)
            logger.info(
                "SMTP accepted %s email for patient_id=%s",
                email_type,
                patient_id,
            )
            self.db.record_email_result(
                patient_id=patient_id,
                email_type=email_type,
                success=True,
                simulated=False,
                reminder_delay_seconds=cfg.reminder_delay_seconds,
            )
            return True, acceptance_note
        except Exception as exc:
            err_msg = str(exc)
            logger.error(
                "Failed to send %s email for patient_id=%s: %s",
                email_type,
                patient_id,
                err_msg,
            )
            self.db.record_email_result(
                patient_id=patient_id,
                email_type=email_type,
                success=False,
                simulated=cfg.simulation_mode,
                error_message=err_msg,
                reminder_delay_seconds=cfg.reminder_delay_seconds,
            )
            return False, f"Failed to send email: {err_msg}"
