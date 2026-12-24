"""Streamlit dashboard for Thumbay Dental Hospital – Automated Google Review System."""

import hmac
import streamlit as st

from config import get_settings
from database import Database, format_dubai_time, utc_now
from email_service import EmailService, validate_patient_email
from excel_export import generate_excel_report
from scheduler import ReviewScheduler


st.set_page_config(
    page_title="Thumbay Dental Hospital – Google Review System",
    page_icon="🦷",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .status-badge {
        padding: 3px 8px;
        border-radius: 12px;
        font-size: 12px;
        font-weight: 600;
        display: inline-block;
    }
    .badge-green { background-color: #d1fae5; color: #065f46; }
    .badge-yellow { background-color: #fef3c7; color: #92400e; }
    .badge-blue { background-color: #dbeafe; color: #1e40af; }
    .badge-red { background-color: #fee2e2; color: #991b1b; }
    .badge-grey { background-color: #e5e7eb; color: #374151; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_core_services():
    """Initialize singleton Database and persistent ReviewScheduler."""
    settings = get_settings()
    db = Database(db_path=settings.db_path)
    scheduler = ReviewScheduler(db=db, settings=settings)
    scheduler.start()
    return db, scheduler


def render_badge(status: str) -> str:
    if status in ("Completed", "Sent"):
        cls = "badge-green"
    elif status in ("Pending", "Reminder Scheduled"):
        cls = "badge-yellow"
    elif status == "Sending":
        cls = "badge-blue"
    elif status == "Failed":
        cls = "badge-red"
    else:
        cls = "badge-grey"
    return f'<span class="status-badge {cls}">{status}</span>'


def check_login(settings) -> bool:
    if st.session_state.get("authenticated", False):
        return True

    col1, col2, col3 = st.columns([1, 1.4, 1])
    with col2:
        st.markdown("## 🦷 Thumbay Dental Hospital")
        st.markdown("#### Marketing Department – Google Review System")
        st.info("Please sign in with your Marketing Department credentials.")

        with st.form("login_form"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign In", use_container_width=True)

        if submitted:
            user_ok = hmac.compare_digest(username.strip(), settings.dashboard_username)
            pass_ok = hmac.compare_digest(password, settings.dashboard_password)
            if user_ok and pass_ok:
                st.session_state["authenticated"] = True
                st.session_state["username"] = username.strip()
                st.rerun()
            else:
                st.error("Invalid username or password.")
    return False


def main():
    settings = get_settings()
    db, scheduler = get_core_services()
    email_svc = EmailService(db=db)

    if not check_login(settings):
        return

    # Sidebar
    with st.sidebar:
        st.markdown("### 🦷 Thumbay Dental Hospital")
        st.caption(f"Signed in as **{st.session_state.get('username', 'marketing')}**")
        if st.button("Sign Out", use_container_width=True):
            st.session_state["authenticated"] = False
            st.rerun()

        st.divider()
        st.markdown("#### System Configuration")
        mode_label = "Simulation Mode (Test)" if settings.simulation_mode else "Live SMTP Mode"
        st.write(f"**Mode:** {mode_label}")
        st.write(f"**SMTP Host:** `{settings.smtp_host}:{settings.smtp_port}`")
        st.write(f"**SMTP User:** `{settings.smtp_username or 'Not set'}`")
        st.write(f"**Timezone:** `{settings.timezone}`")
        st.write(f"**Reminder Delay:** {settings.reminder_delay_seconds // 3600}h ({settings.reminder_delay_seconds}s)")
        st.write(f"**Retention Window:** {settings.retention_seconds // 86400} days")
        st.write(f"**Review URL:** [Google Link]({settings.google_review_url})")

        st.divider()
        st.markdown("#### Excel Reporting")
        all_patients_for_export = db.list_patients("All")
        excel_bytes = generate_excel_report(all_patients_for_export)
        ts_name = format_dubai_time(utc_now().isoformat(), "%Y%m%d_%H%M%S")
        st.download_button(
            label="📥 Download Tracking Sheet (.xlsx)",
            data=excel_bytes,
            file_name=f"thumbay_dental_reviews_{ts_name}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
        st.caption(
            "Data Governance: Downloaded Excel reports are subject to hospital "
            "7-day retention and access policies."
        )

        st.divider()
        if st.button("🧹 Run Retention Cleanup Now", use_container_width=True):
            purged = db.purge_expired_records()
            for item in purged:
                scheduler.cancel_all_patient_jobs(item["id"])
            st.success(f"Purged {len(purged)} expired record(s).")

    # Header & Mode Banner
    st.title("Automated Google Review Request Dashboard")
    if settings.simulation_mode:
        st.warning(
            "**SIMULATION MODE ACTIVE:** Emails are logged locally and NOT sent via SMTP. "
            "Do not use real patient email addresses in development mode."
        )
    else:
        st.info(
            "**LIVE SMTP MODE ACTIVE:** Emails are sent via "
            f"`{settings.smtp_host}:{settings.smtp_port}` as `{settings.smtp_username}`. "
            "Use only test email addresses until Hospital IT & Management approve production."
        )

    # Summary Cards
    metrics = db.get_summary_metrics()
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Total Registered", metrics["total_patients"])
    c2.metric("First Emails Sent", metrics["first_emails_sent"])
    c3.metric("Reminders Sent", metrics["reminders_sent"])
    c4.metric("Reviews Completed", metrics["reviews_completed"])
    c5.metric("Pending Reminders", metrics["pending_reminders"])
    c6.metric("Failed Emails", metrics["failed_emails"])

    st.divider()

    # Test Email Connection Tool
    with st.expander("🔌 Test Email Connection (SMTP Diagnostics)", expanded=False):
        st.caption(
            "Enter your own test email address to verify SMTP connectivity, authentication, "
            "and message acceptance. Do not use real patient email addresses."
        )
        with st.form("test_smtp_form"):
            t_col1, t_col2 = st.columns([3, 1])
            with t_col1:
                test_recipient = st.text_input(
                    "Test Recipient Email",
                    placeholder="your.test.inbox@gmail.com",
                    label_visibility="collapsed",
                )
            with t_col2:
                test_submitted = st.form_submit_button(
                    "Test Email Connection",
                    use_container_width=True,
                )
        if test_submitted:
            with st.spinner("Testing SMTP connection and authentication..."):
                t_ok, t_msg = email_svc.test_smtp_connection(test_recipient)
            if t_ok:
                st.success(t_msg)
            else:
                st.error(t_msg)

    # Stage 1 – Manual Patient Entry
    st.subheader("Stage 1 – Manual Patient Entry")
    with st.form("add_patient_form", clear_on_submit=True):
        col_in, col_btn = st.columns([3, 1])
        with col_in:
            raw_email = st.text_input(
                "Patient Email Address",
                placeholder="patient.test@example.com",
                label_visibility="collapsed",
            )
        with col_btn:
            add_submitted = st.form_submit_button(
                "Add Patient & Send Email",
                type="primary",
                use_container_width=True,
            )

    if add_submitted:
        valid, result = validate_patient_email(raw_email)
        if not valid:
            st.error(result)
        else:
            existing = db.get_active_patient_by_email(result)
            if existing is not None:
                st.warning(
                    f"An active record already exists for **{result}** "
                    f"(1st Email: `{existing['first_email_status']}`, "
                    f"Reminder: `{existing['reminder_status']}`, "
                    f"Review: `{existing['review_status']}`). "
                    "Use the Search box below to retry or delete that record."
                )
            else:
                patient = db.create_patient(result)
                scheduler.schedule_expiry_job(patient["id"], patient["expires_at"])
                ok, msg = email_svc.send_patient_email(patient["id"], "first")
                updated = db.get_patient(patient["id"])
                if ok and updated and updated["reminder_scheduled_at"]:
                    scheduler.schedule_reminder_job(
                        patient["id"], updated["reminder_scheduled_at"]
                    )
                    st.session_state["last_action_msg"] = (
                        "success",
                        f"Registered **{result}**. {msg} "
                        f"24-hour reminder scheduled for {format_dubai_time(updated['reminder_scheduled_at'])} (Asia/Dubai).",
                    )
                else:
                    st.session_state["last_action_msg"] = (
                        "error",
                        f"Registered **{result}**, but first email FAILED: {msg}. "
                        "No reminder was scheduled. You can Retry Sending or Delete the record below.",
                    )
                st.rerun()

    if "last_action_msg" in st.session_state:
        level, text = st.session_state.pop("last_action_msg")
        if level == "success":
            st.success(text)
        else:
            st.error(text)

    st.divider()

    # Patient Management & Search Table
    st.subheader("Patient Review Tracking & Search")
    s_col, f_col = st.columns([1.5, 3.5])
    with s_col:
        search_query = st.text_input(
            "Search by patient email",
            placeholder="Search email...",
            key="patient_search_input",
        )
    with f_col:
        filter_choice = st.radio(
            "Filter patients",
            options=[
                "All patients",
                "Pending",
                "Reminder Scheduled",
                "Reminder sent",
                "Completed",
                "Failed",
            ],
            horizontal=True,
        )

    filter_map = {
        "All patients": "All",
        "Pending": "Pending",
        "Reminder Scheduled": "Reminder Scheduled",
        "Reminder sent": "Reminder sent",
        "Completed": "Completed",
        "Failed": "Failed",
    }
    patients = db.list_patients(filter_map[filter_choice], search_query=search_query)

    if not patients:
        st.info("No patient records match the current search or filter.")
    else:
        hdr = st.columns([1.9, 1.3, 0.9, 1.3, 1.2, 1.3, 1.0, 1.3, 2.6])
        headers = [
            "Patient Email",
            "Registered (Dubai)",
            "1st Email",
            "1st Sent (Dubai)",
            "Reminder",
            "Reminder Due (Dubai)",
            "Review Status",
            "Expires (Dubai)",
            "Actions",
        ]
        for col, title in zip(hdr, headers):
            col.markdown(f"**{title}**")

        for p in patients:
            cols = st.columns([1.9, 1.3, 0.9, 1.3, 1.2, 1.3, 1.0, 1.3, 2.6])
            cols[0].write(p["email"])
            cols[1].write(format_dubai_time(p["registered_at"]))
            cols[2].markdown(render_badge(p["first_email_status"]), unsafe_allow_html=True)
            cols[3].write(format_dubai_time(p["first_email_sent_at"]))
            cols[4].markdown(render_badge(p["reminder_status"]), unsafe_allow_html=True)
            rem_time = p["reminder_sent_at"] or p["reminder_scheduled_at"]
            cols[5].write(format_dubai_time(rem_time))
            cols[6].markdown(render_badge(p["review_status"]), unsafe_allow_html=True)
            cols[7].write(format_dubai_time(p["expires_at"]))

            with cols[8]:
                b1, b2, b3 = st.columns(3)
                if p["review_status"] == "Pending":
                    if b1.button(
                        "Mark as Reviewed",
                        key=f"mark_{p['id']}",
                        type="primary",
                        use_container_width=True,
                    ):
                        db.mark_as_reviewed(p["id"])
                        scheduler.cancel_patient_reminder(p["id"])
                        st.rerun()

                if p["review_status"] == "Pending" and p["reminder_status"] == "Reminder Scheduled":
                    if b2.button(
                        "Cancel Follow-up",
                        key=f"cancel_{p['id']}",
                        use_container_width=True,
                    ):
                        db.cancel_followup(p["id"])
                        scheduler.cancel_patient_reminder(p["id"])
                        st.rerun()

                if p["first_email_status"] == "Failed" or (
                    p["reminder_status"] == "Failed" and p["review_status"] == "Pending"
                ):
                    retry_type = (
                        "first" if p["first_email_status"] == "Failed" else "reminder"
                    )
                    if b2.button(
                        "Retry Sending",
                        key=f"retry_{p['id']}",
                        use_container_width=True,
                    ):
                        ok_r, msg_r = email_svc.send_patient_email(p["id"], retry_type)
                        updated_p = db.get_patient(p["id"])
                        if (
                            ok_r
                            and retry_type == "first"
                            and updated_p
                            and updated_p["reminder_scheduled_at"]
                        ):
                            scheduler.schedule_reminder_job(
                                p["id"], updated_p["reminder_scheduled_at"]
                            )
                        st.session_state["last_action_msg"] = (
                            "success" if ok_r else "error",
                            msg_r,
                        )
                        st.rerun()

                # Delete button on every record regardless of status
                if st.session_state.get("confirm_delete_id") == p["id"]:
                    if b3.button(
                        "Confirm Delete",
                        key=f"confirm_del_{p['id']}",
                        type="primary",
                        use_container_width=True,
                    ):
                        scheduler.delete_patient_completely(p["id"])
                        st.session_state.pop("confirm_delete_id", None)
                        st.rerun()
                    if b2.button(
                        "Keep",
                        key=f"cancel_del_{p['id']}",
                        use_container_width=True,
                    ):
                        st.session_state.pop("confirm_delete_id", None)
                        st.rerun()
                else:
                    if b3.button(
                        "Delete",
                        key=f"del_{p['id']}",
                        use_container_width=True,
                    ):
                        st.session_state["confirm_delete_id"] = p["id"]
                        st.rerun()

            if p.get("first_email_error"):
                st.caption(f"First email error for {p['email']}: `{p['first_email_error']}`")
            if p.get("reminder_error"):
                st.caption(f"Reminder error for {p['email']}: `{p['reminder_error']}`")

    st.divider()

    # Operational Stats & Audit Logs
    tab_stats, tab_logs = st.tabs(
        ["📊 Anonymized Daily Statistics", "📧 Recent Email Delivery Logs (No PII)"]
    )
    with tab_stats:
        stats = db.get_anonymized_stats()
        if stats:
            st.dataframe(stats, use_container_width=True, hide_index=True)
        else:
            st.caption("No statistics recorded yet.")

    with tab_logs:
        logs = db.get_recent_email_logs(limit=50)
        if logs:
            for item in logs:
                item["created_at"] = format_dubai_time(item["created_at"])
            st.dataframe(logs, use_container_width=True, hide_index=True)
        else:
            st.caption("No email logs recorded yet.")


if __name__ == "__main__":
    main()
