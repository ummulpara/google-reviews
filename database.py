"""SQLite database layer for Thumbay Dental Hospital Review System."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import pytz

from config import get_settings


def get_dubai_tz():
    return pytz.timezone(get_settings().timezone)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def from_iso(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def format_dubai_time(val: Optional[str], fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """Format a UTC ISO timestamp string in Asia/Dubai timezone."""
    if not val:
        return "—"
    dt = from_iso(val)
    if dt is None:
        return "—"
    dubai_dt = dt.astimezone(get_dubai_tz())
    return dubai_dt.strftime(fmt)


def dubai_today_str() -> str:
    return utc_now().astimezone(get_dubai_tz()).strftime("%Y-%m-%d")


class Database:
    """Thread-safe SQLite repository for patient review tracking."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or get_settings().db_path
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS patients (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL,
                    registered_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    first_email_status TEXT NOT NULL DEFAULT 'Pending',
                    first_email_sent_at TEXT,
                    first_email_error TEXT,
                    reminder_status TEXT NOT NULL DEFAULT 'Not Scheduled',
                    reminder_scheduled_at TEXT,
                    reminder_sent_at TEXT,
                    reminder_error TEXT,
                    reminder_job_id TEXT,
                    expiry_job_id TEXT,
                    review_status TEXT NOT NULL DEFAULT 'Pending',
                    completed_at TEXT,
                    emails_sent_count INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_patients_email ON patients(lower(email));"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_patients_expires ON patients(expires_at);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS email_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id INTEGER NOT NULL,
                    email_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS anonymized_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    stat_date TEXT NOT NULL UNIQUE,
                    total_registered INTEGER NOT NULL DEFAULT 0,
                    first_emails_sent INTEGER NOT NULL DEFAULT 0,
                    reminders_sent INTEGER NOT NULL DEFAULT 0,
                    reviews_completed INTEGER NOT NULL DEFAULT 0,
                    failed_emails INTEGER NOT NULL DEFAULT 0,
                    expired_purged INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            self._migrate_schema(conn)

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Apply safe, idempotent migrations to existing databases."""
        # 1. Normalize legacy 'Scheduled' reminder_status to 'Reminder Scheduled'
        conn.execute(
            """
            UPDATE patients
            SET reminder_status = 'Reminder Scheduled'
            WHERE reminder_status = 'Scheduled';
            """
        )

        # 2. Remove identifiable recipient_email column from email_logs if present
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(email_logs);").fetchall()]
        if "recipient_email" in cols:
            conn.execute(
                """
                CREATE TABLE email_logs_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id INTEGER NOT NULL,
                    email_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
                );
                """
            )
            conn.execute(
                """
                INSERT INTO email_logs_new (id, patient_id, email_type, status, error_message, created_at)
                SELECT id, patient_id, email_type, status, error_message, created_at FROM email_logs;
                """
            )
            conn.execute("DROP TABLE email_logs;")
            conn.execute("ALTER TABLE email_logs_new RENAME TO email_logs;")

    def _increment_stat(self, conn: sqlite3.Connection, column: str, amount: int = 1) -> None:
        allowed = {
            "total_registered",
            "first_emails_sent",
            "reminders_sent",
            "reviews_completed",
            "failed_emails",
            "expired_purged",
        }
        if column not in allowed:
            raise ValueError(f"Invalid stat column: {column}")
        today = dubai_today_str()
        conn.execute(
            """
            INSERT INTO anonymized_stats (stat_date) VALUES (?)
            ON CONFLICT(stat_date) DO NOTHING;
            """,
            (today,),
        )
        conn.execute(
            f"UPDATE anonymized_stats SET {column} = {column} + ? WHERE stat_date = ?;",
            (amount, today),
        )

    def get_active_patient_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Return the active (non-expired) patient record for an email, if any."""
        now_iso = to_iso(utc_now())
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM patients
                WHERE lower(email) = lower(?) AND expires_at > ?
                LIMIT 1;
                """,
                (email.strip(), now_iso),
            ).fetchone()
            return dict(row) if row else None

    def has_active_duplicate(self, email: str) -> bool:
        """Check if an active (non-expired) record exists for this email."""
        return self.get_active_patient_by_email(email) is not None

    def create_patient(
        self,
        email: str,
        retention_seconds: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Register a new patient. Reminder is NOT scheduled until 1st email is accepted."""
        settings = get_settings()
        ret_sec = (
            retention_seconds
            if retention_seconds is not None
            else settings.retention_seconds
        )

        now = utc_now()
        expires_at = now + timedelta(seconds=ret_sec)
        clean_email = email.strip().lower()

        with self._connect() as conn:
            if (
                conn.execute(
                    "SELECT id FROM patients WHERE lower(email) = ? AND expires_at > ? LIMIT 1;",
                    (clean_email, to_iso(now)),
                ).fetchone()
                is not None
            ):
                raise ValueError(f"An active record already exists for {clean_email}.")

            cur = conn.execute(
                """
                INSERT INTO patients (
                    email, registered_at, expires_at,
                    first_email_status, reminder_status,
                    reminder_scheduled_at, review_status, emails_sent_count
                ) VALUES (?, ?, ?, 'Pending', 'Not Scheduled', NULL, 'Pending', 0);
                """,
                (clean_email, to_iso(now), to_iso(expires_at)),
            )
            patient_id = cur.lastrowid
            self._increment_stat(conn, "total_registered", 1)
            row = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            return dict(row)

    def get_patient(self, patient_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_patients(
        self, filter_mode: str = "All", search_query: str = ""
    ) -> List[Dict[str, Any]]:
        """List patients with optional status filtering and email search."""
        clauses = []
        params: List[Any] = []

        if filter_mode == "Pending":
            clauses.append("review_status = 'Pending'")
        elif filter_mode == "Reminder Scheduled":
            clauses.append("reminder_status = 'Reminder Scheduled'")
        elif filter_mode == "Completed":
            clauses.append("review_status = 'Completed'")
        elif filter_mode == "Reminder sent":
            clauses.append("reminder_status = 'Sent'")
        elif filter_mode == "Failed":
            clauses.append("(first_email_status = 'Failed' OR reminder_status = 'Failed')")

        if search_query and search_query.strip():
            clauses.append("lower(email) LIKE lower(?)")
            params.append(f"%{search_query.strip()}%")

        query = "SELECT * FROM patients"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY registered_at DESC, id DESC;"

        with self._connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            return [dict(r) for r in rows]

    def set_job_ids(
        self,
        patient_id: int,
        reminder_job_id: Optional[str] = None,
        expiry_job_id: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            if reminder_job_id is not None:
                conn.execute(
                    "UPDATE patients SET reminder_job_id = ? WHERE id = ?;",
                    (reminder_job_id, patient_id),
                )
            if expiry_job_id is not None:
                conn.execute(
                    "UPDATE patients SET expiry_job_id = ? WHERE id = ?;",
                    (expiry_job_id, patient_id),
                )

    def mark_email_sending(self, patient_id: int, email_type: str) -> None:
        """Transition email status to Sending before attempting SMTP delivery."""
        with self._connect() as conn:
            if email_type == "first":
                conn.execute(
                    "UPDATE patients SET first_email_status = 'Sending' WHERE id = ?;",
                    (patient_id,),
                )
            elif email_type == "reminder":
                conn.execute(
                    "UPDATE patients SET reminder_status = 'Sending' WHERE id = ?;",
                    (patient_id,),
                )

    def record_email_result(
        self,
        patient_id: int,
        email_type: str,
        success: bool,
        simulated: bool = False,
        error_message: Optional[str] = None,
        reminder_delay_seconds: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Record first or reminder email outcome. Never marks failed as sent."""
        now = utc_now()
        now_iso = to_iso(now)
        log_status = ("Simulated" if simulated else "Sent") if success else "Failed"
        r_delay = (
            reminder_delay_seconds
            if reminder_delay_seconds is not None
            else get_settings().reminder_delay_seconds
        )

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            if row is None:
                return None

            if email_type == "first":
                if success:
                    rem_at_iso = to_iso(now + timedelta(seconds=r_delay))
                    conn.execute(
                        """
                        UPDATE patients
                        SET first_email_status = 'Sent',
                            first_email_sent_at = ?,
                            first_email_error = NULL,
                            reminder_status = 'Reminder Scheduled',
                            reminder_scheduled_at = ?,
                            emails_sent_count = emails_sent_count + 1
                        WHERE id = ?;
                        """,
                        (now_iso, rem_at_iso, patient_id),
                    )
                    self._increment_stat(conn, "first_emails_sent", 1)
                else:
                    conn.execute(
                        """
                        UPDATE patients
                        SET first_email_status = 'Failed',
                            first_email_error = ?,
                            reminder_status = 'Not Scheduled',
                            reminder_scheduled_at = NULL
                        WHERE id = ?;
                        """,
                        (error_message or "Unknown SMTP error", patient_id),
                    )
                    self._increment_stat(conn, "failed_emails", 1)
            elif email_type == "reminder":
                if success:
                    conn.execute(
                        """
                        UPDATE patients
                        SET reminder_status = 'Sent',
                            reminder_sent_at = ?,
                            reminder_error = NULL,
                            emails_sent_count = emails_sent_count + 1
                        WHERE id = ?;
                        """,
                        (now_iso, patient_id),
                    )
                    self._increment_stat(conn, "reminders_sent", 1)
                else:
                    conn.execute(
                        """
                        UPDATE patients
                        SET reminder_status = 'Failed',
                            reminder_error = ?
                        WHERE id = ?;
                        """,
                        (error_message or "Unknown SMTP error", patient_id),
                    )
                    self._increment_stat(conn, "failed_emails", 1)
            else:
                raise ValueError(f"Unsupported email_type: {email_type}")

            conn.execute(
                """
                INSERT INTO email_logs (
                    patient_id, email_type, status, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?);
                """,
                (patient_id, email_type, log_status, error_message, now_iso),
            )
            updated = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def mark_as_reviewed(self, patient_id: int) -> Optional[Dict[str, Any]]:
        """Mark patient review as Completed, set timestamp, and cancel pending reminder."""
        now_iso = to_iso(utc_now())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            if row is None:
                return None
            if row["review_status"] != "Completed":
                new_rem_status = (
                    "Cancelled"
                    if row["reminder_status"] in ("Reminder Scheduled", "Not Scheduled", "Failed")
                    else row["reminder_status"]
                )
                conn.execute(
                    """
                    UPDATE patients
                    SET review_status = 'Completed',
                        completed_at = ?,
                        reminder_status = ?
                    WHERE id = ?;
                    """,
                    (now_iso, new_rem_status, patient_id),
                )
                self._increment_stat(conn, "reviews_completed", 1)
            updated = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def cancel_followup(self, patient_id: int) -> Optional[Dict[str, Any]]:
        """Manually cancel follow-up reminder for a patient."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            if row is None:
                return None
            if row["reminder_status"] in ("Reminder Scheduled", "Not Scheduled", "Failed"):
                conn.execute(
                    """
                    UPDATE patients
                    SET reminder_status = 'Cancelled',
                        review_status = CASE
                            WHEN review_status = 'Pending' THEN 'Cancelled'
                            ELSE review_status
                        END
                    WHERE id = ?;
                    """,
                    (patient_id,),
                )
            updated = conn.execute(
                "SELECT * FROM patients WHERE id = ?;", (patient_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def delete_patient(self, patient_id: int, count_as_expired: bool = False) -> bool:
        """Delete identifiable patient record and its email logs."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM patients WHERE id = ?;", (patient_id,))
            deleted = cur.rowcount > 0
            if deleted and count_as_expired:
                self._increment_stat(conn, "expired_purged", 1)
            return deleted

    def purge_expired_records(self) -> List[Dict[str, Any]]:
        """Delete all patient records past their 7-day retention expiry."""
        now_iso = to_iso(utc_now())
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, reminder_job_id, expiry_job_id FROM patients WHERE expires_at <= ?;",
                (now_iso,),
            ).fetchall()
            expired = [dict(r) for r in rows]
            if expired:
                conn.execute(
                    "DELETE FROM patients WHERE expires_at <= ?;",
                    (now_iso,),
                )
                self._increment_stat(conn, "expired_purged", len(expired))
            return expired

    def get_summary_metrics(self) -> Dict[str, int]:
        """Compute live dashboard summary card counts."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_patients,
                    SUM(CASE WHEN first_email_status = 'Sent' THEN 1 ELSE 0 END) AS first_emails_sent,
                    SUM(CASE WHEN reminder_status = 'Sent' THEN 1 ELSE 0 END) AS reminders_sent,
                    SUM(CASE WHEN review_status = 'Completed' THEN 1 ELSE 0 END) AS reviews_completed,
                    SUM(CASE WHEN review_status = 'Pending' AND reminder_status = 'Reminder Scheduled' THEN 1 ELSE 0 END) AS pending_reminders,
                    SUM(CASE WHEN first_email_status = 'Failed' OR reminder_status = 'Failed' THEN 1 ELSE 0 END) AS failed_emails
                FROM patients;
                """
            ).fetchone()
            return {
                "total_patients": int(row["total_patients"] or 0),
                "first_emails_sent": int(row["first_emails_sent"] or 0),
                "reminders_sent": int(row["reminders_sent"] or 0),
                "reviews_completed": int(row["reviews_completed"] or 0),
                "pending_reminders": int(row["pending_reminders"] or 0),
                "failed_emails": int(row["failed_emails"] or 0),
            }

    def get_anonymized_stats(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM anonymized_stats ORDER BY stat_date DESC LIMIT 30;"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_email_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM email_logs ORDER BY id DESC LIMIT ?;", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
