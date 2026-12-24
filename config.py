"""Centralized configuration for Thumbay Dental Hospital Review System."""

import os
from dataclasses import dataclass
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")


def _parse_bool(val: str, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    simulation_mode: bool
    dashboard_username: str
    dashboard_password: str
    google_review_url: str
    timezone: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    smtp_username: str
    smtp_password: str
    smtp_from_name: str
    smtp_from_email: str
    db_path: str
    scheduler_db_path: str
    reminder_delay_seconds: int
    retention_seconds: int
    retention_sweep_interval_seconds: int


def get_settings() -> Settings:
    """Load settings from .env (with override=True) and environment variables."""
    env_file = os.getenv("APP_ENV_FILE", ENV_PATH)
    if env_file and os.path.exists(env_file):
        load_dotenv(dotenv_path=env_file, override=True)

    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    raw_password = os.getenv("SMTP_PASSWORD", "").strip()
    # Google App Passwords are often copied with spaces (16 chars in 4 groups)
    if smtp_host.lower() == "smtp.gmail.com" and len(raw_password.replace(" ", "")) == 16:
        raw_password = raw_password.replace(" ", "")

    db_rel = os.getenv("DB_PATH", "data/reviews.db").strip()
    sched_rel = os.getenv("SCHEDULER_DB_PATH", "data/scheduler_jobs.db").strip()
    db_path = db_rel if os.path.isabs(db_rel) else os.path.join(BASE_DIR, db_rel)
    sched_path = sched_rel if os.path.isabs(sched_rel) else os.path.join(BASE_DIR, sched_rel)

    return Settings(
        simulation_mode=_parse_bool(os.getenv("SIMULATION_MODE", "true"), default=True),
        dashboard_username=os.getenv("DASHBOARD_USERNAME", "marketing").strip(),
        dashboard_password=os.getenv("DASHBOARD_PASSWORD", "thumbay2026"),
        google_review_url=os.getenv(
            "GOOGLE_REVIEW_URL", "https://g.page/r/thumbay-dental-hospital/review"
        ).strip(),
        timezone=os.getenv("APP_TIMEZONE", "Asia/Dubai").strip(),
        smtp_host=smtp_host,
        smtp_port=int(os.getenv("SMTP_PORT", "587")),
        smtp_use_tls=_parse_bool(os.getenv("SMTP_USE_TLS", "true"), default=True),
        smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
        smtp_password=raw_password,
        smtp_from_name=os.getenv(
            "SMTP_FROM_NAME", "Marketing Team - Thumbay Dental Hospital"
        ).strip(),
        smtp_from_email=os.getenv(
            "SMTP_FROM_EMAIL", os.getenv("SMTP_USERNAME", "reviews@thumbaydental.example.com")
        ).strip(),
        db_path=db_path,
        scheduler_db_path=sched_path,
        reminder_delay_seconds=int(os.getenv("REMINDER_DELAY_SECONDS", "86400")),
        retention_seconds=int(os.getenv("RETENTION_SECONDS", "604800")),
        retention_sweep_interval_seconds=int(
            os.getenv("RETENTION_SWEEP_INTERVAL_SECONDS", "3600")
        ),
    )
