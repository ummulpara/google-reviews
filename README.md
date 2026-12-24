# Thumbay Dental Hospital – Automated Google Review Email System

A lightweight Python & Streamlit web application for the Marketing Department of Thumbay Dental Hospital to automate Google Review request emails, manage patient review status, and enforce a strict 7-day data retention policy.

## Features

- **Stage 1 – Manual Patient Entry:** Validates email syntax, prevents duplicate active records, logs registration in `Asia/Dubai` time, sends the first review request email immediately, and schedules a 24-hour reminder.
- **Stage 2 – First Email:** Responsive HTML email (`templates/first_email.html`) with a prominent **"Share Your Experience on Google"** button pointing to the configured `GOOGLE_REVIEW_URL`.
- **Stage 3 – Manual Review-Status Management:** One-click **"Mark as Reviewed"** updates status to `Completed`, records completion timestamp, and immediately cancels the scheduled 24-hour reminder. Also supports **"Cancel Follow-up"** and **"Retry Failed Email"**.
- **Stage 4 – Automatic 24-Hour Reminder:** Sends a polite, one-time reminder (`templates/reminder_email.html`) after 24 hours if not marked completed. Maximum of **2 emails per patient** is strictly enforced.
- **7-Day Data Retention:** Automatically purges identifiable patient records, email addresses, and email logs after 7 days (persisted across application restarts via SQLite-backed APScheduler). Retains only anonymized daily operational statistics.
- **Excel Reporting:** Exports a formatted `.xlsx` tracking sheet with conditional formatting (Green = Completed, Yellow = Pending, Red = Failed, Grey = Expired).
- **Security & Simulation Mode:** Credentials stored in environment variables, dashboard login protection, and `SIMULATION_MODE=true` by default for safe testing.

## Project Structure

```text
thumbay-dental-reviews/
├── app.py                  # Streamlit dashboard & authentication
├── config.py               # Environment variable configuration
├── database.py             # SQLite repository, Asia/Dubai formatting, 7-day purge
├── email_service.py        # Email validation, HTML template rendering, SMTP/Simulation
├── scheduler.py            # Persistent SQLite-backed APScheduler
├── excel_export.py         # Pandas + OpenPyXL report generator
├── templates/
│   ├── first_email.html    # Initial Google Review request email
│   └── reminder_email.html # 24-hour gentle reminder email
├── tests/
│   └── test_app.py         # Automated pytest suite (8 required scenarios)
├── requirements.txt
└── .env.example
```

## Setup & Installation

1. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Configure environment variables:
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` to set `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD`, `GOOGLE_REVIEW_URL`, and SMTP settings when approved by Hospital IT & Management.

## Running the Application

```powershell
streamlit run app.py
```

Default development login (from `.env.example` / `config.py`):
- **Username:** `marketing`
- **Password:** `thumbay2026` (or the value set in `.env`)

## Running Automated Tests

```powershell
pytest -v
```

The test suite uses accelerated intervals (1–4 seconds) to verify immediate email sending, 24-hour reminder scheduling, immediate cancellation on "Mark as Reviewed", 2-email cap, 7-day deletion, persistence across scheduler restarts, failed email handling/retry, and Excel export.

## Governance & Production Checklist

- Keep `SIMULATION_MODE=true` during development and QA.
- Do not enter real patient email addresses in development mode.
- Obtain Hospital IT and Management approval before configuring live hospital SMTP credentials and setting `SIMULATION_MODE=false`.
- Downloaded Excel reports contain patient email addresses and must be handled under hospital 7-day retention and access policies.
