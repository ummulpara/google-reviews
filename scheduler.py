"""Persistent APScheduler service for 24-hour reminders and 7-day retention."""

import logging
import os
import sqlite3
from datetime import timezone
from typing import Optional

from apscheduler.jobstores.base import JobLookupError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
import pytz

from config import Settings, get_settings
from database import Database, from_iso
from email_service import EmailService

logger = logging.getLogger(__name__)


def run_reminder_job(patient_id: int, db_path: str) -> None:
    """Module-level job function for APScheduler persistence across restarts."""
    db = Database(db_path=db_path)
    patient = db.get_patient(patient_id)
    if not patient:
        logger.info("Reminder skipped: patient_id=%s no longer exists.", patient_id)
        return
    if patient["review_status"] == "Completed":
        logger.info("Reminder skipped: patient_id=%s already marked Completed.", patient_id)
        return
    if patient["review_status"] == "Cancelled" or patient["reminder_status"] != "Reminder Scheduled":
        logger.info(
            "Reminder skipped: patient_id=%s status is review=%s, reminder=%s.",
            patient_id,
            patient["review_status"],
            patient["reminder_status"],
        )
        return
    if patient["first_email_status"] != "Sent":
        logger.info("Reminder skipped: patient_id=%s first email was not accepted.", patient_id)
        return
    if patient["emails_sent_count"] >= 2:
        logger.info("Reminder skipped: patient_id=%s already reached max 2 emails.", patient_id)
        return

    email_svc = EmailService(db=db)
    email_svc.send_patient_email(patient_id, "reminder")


def run_expiry_job(patient_id: int, db_path: str, scheduler_db_path: Optional[str] = None) -> None:
    """Module-level job function to purge an expired patient record after 7 days."""
    db = Database(db_path=db_path)
    deleted = db.delete_patient(patient_id, count_as_expired=True)
    if scheduler_db_path and os.path.exists(scheduler_db_path):
        _remove_jobs_from_sqlite(scheduler_db_path, [f"reminder_{patient_id}"])
    if deleted:
        logger.info("7-day retention: deleted patient_id=%s.", patient_id)


def _remove_jobs_from_sqlite(scheduler_db_path: str, job_ids: list) -> None:
    if not job_ids or not os.path.exists(scheduler_db_path):
        return
    try:
        conn = sqlite3.connect(scheduler_db_path, timeout=10.0)
        placeholders = ",".join("?" for _ in job_ids)
        conn.execute(
            f"DELETE FROM apscheduler_jobs WHERE id IN ({placeholders});",
            tuple(job_ids),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def run_retention_sweep_job(db_path: str, scheduler_db_path: Optional[str] = None) -> None:
    """Periodic sweep to delete any expired records and their remaining scheduler jobs."""
    db = Database(db_path=db_path)
    expired = db.purge_expired_records()
    if expired:
        if scheduler_db_path:
            job_ids = []
            for item in expired:
                job_ids.append(f"reminder_{item['id']}")
                job_ids.append(f"expiry_{item['id']}")
            _remove_jobs_from_sqlite(scheduler_db_path, job_ids)
        logger.info("Retention sweep purged %d expired patient record(s).", len(expired))


class ReviewScheduler:
    """Manages persistent background jobs using SQLite-backed APScheduler."""

    def __init__(self, db: Database, settings: Optional[Settings] = None):
        self.db = db
        self.settings = settings or get_settings()
        self.scheduler_db_path = os.path.abspath(self.settings.scheduler_db_path)
        parent = os.path.dirname(self.scheduler_db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        jobstores = {
            "default": SQLAlchemyJobStore(url=f"sqlite:///{self.scheduler_db_path}")
        }
        self.scheduler = BackgroundScheduler(
            jobstores=jobstores,
            timezone=pytz.timezone(self.settings.timezone),
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": None,
            },
        )
        self._started = False

    def start(self) -> None:
        if not self._started:
            self.scheduler.start()
            self._started = True
            run_retention_sweep_job(self.db.db_path, self.scheduler_db_path)
            self.scheduler.add_job(
                run_retention_sweep_job,
                trigger="interval",
                seconds=self.settings.retention_sweep_interval_seconds,
                args=[self.db.db_path, self.scheduler_db_path],
                id="retention_sweep",
                replace_existing=True,
                misfire_grace_time=None,
            )
            logger.info("ReviewScheduler started with persistent SQLite jobstore.")

    def shutdown(self, wait: bool = True) -> None:
        if self._started:
            self.scheduler.shutdown(wait=wait)
            self._started = False

    def schedule_expiry_job(self, patient_id: int, expires_at_iso: str) -> None:
        """Schedule the 7-day deletion job for a patient."""
        exp_dt = from_iso(expires_at_iso)
        if exp_dt is None:
            raise ValueError("Invalid expiry timestamp.")
        expiry_job_id = f"expiry_{patient_id}"
        self.scheduler.add_job(
            run_expiry_job,
            trigger="date",
            run_date=exp_dt.astimezone(timezone.utc),
            args=[patient_id, self.db.db_path, self.scheduler_db_path],
            id=expiry_job_id,
            replace_existing=True,
            misfire_grace_time=None,
        )
        self.db.set_job_ids(patient_id, expiry_job_id=expiry_job_id)

    def schedule_reminder_job(self, patient_id: int, reminder_scheduled_at_iso: str) -> None:
        """Schedule the single 24-hour reminder job after 1st email acceptance."""
        rem_dt = from_iso(reminder_scheduled_at_iso)
        if rem_dt is None:
            raise ValueError("Invalid reminder timestamp.")
        reminder_job_id = f"reminder_{patient_id}"
        self.scheduler.add_job(
            run_reminder_job,
            trigger="date",
            run_date=rem_dt.astimezone(timezone.utc),
            args=[patient_id, self.db.db_path],
            id=reminder_job_id,
            replace_existing=True,
            misfire_grace_time=None,
        )
        self.db.set_job_ids(patient_id, reminder_job_id=reminder_job_id)

    def schedule_patient_jobs(
        self,
        patient_id: int,
        reminder_scheduled_at_iso: Optional[str],
        expires_at_iso: str,
    ) -> None:
        """Schedule expiry job and (if provided) reminder job for a patient."""
        self.schedule_expiry_job(patient_id, expires_at_iso)
        if reminder_scheduled_at_iso:
            self.schedule_reminder_job(patient_id, reminder_scheduled_at_iso)

    def cancel_patient_reminder(self, patient_id: int) -> bool:
        """Immediately cancel the scheduled 24-hour reminder job."""
        job_id = f"reminder_{patient_id}"
        try:
            self.scheduler.remove_job(job_id)
            logger.info("Cancelled scheduled reminder job %s.", job_id)
            return True
        except JobLookupError:
            return False

    def cancel_all_patient_jobs(self, patient_id: int) -> None:
        """Cancel all reminder and expiry jobs associated with a patient."""
        for job_id in (f"reminder_{patient_id}", f"expiry_{patient_id}"):
            try:
                self.scheduler.remove_job(job_id)
            except JobLookupError:
                pass
        # Belt-and-suspenders: scan any job whose first arg matches patient_id
        for job in self.scheduler.get_jobs():
            if job.args and len(job.args) >= 1 and job.args[0] == patient_id:
                try:
                    self.scheduler.remove_job(job.id)
                except JobLookupError:
                    pass

    def delete_patient_completely(self, patient_id: int) -> bool:
        """Remove all scheduled jobs for patient_id and delete DB record."""
        self.cancel_all_patient_jobs(patient_id)
        return self.db.delete_patient(patient_id, count_as_expired=False)

    def has_job(self, job_id: str) -> bool:
        return self.scheduler.get_job(job_id) is not None
