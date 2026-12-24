"""Excel export with OpenPyXL conditional formatting for patient review tracking."""

from io import BytesIO
from typing import Dict, List, Any

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.formatting.rule import CellIsRule
from openpyxl.utils import get_column_letter

from database import format_dubai_time, from_iso, utc_now


STATUS_FILLS = {
    "Completed": PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid"),
    "Sent": PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid"),
    "Pending": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
    "Sending": PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid"),
    "Reminder Scheduled": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
    "Scheduled": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
    "Failed": PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid"),
    "Expired": PatternFill(start_color="E5E7EB", end_color="E5E7EB", fill_type="solid"),
    "Cancelled": PatternFill(start_color="E5E7EB", end_color="E5E7EB", fill_type="solid"),
}


def build_tracking_dataframe(patients: List[Dict[str, Any]]) -> pd.DataFrame:
    """Transform patient DB rows into the required Excel report schema."""
    now = utc_now()
    rows = []
    for p in patients:
        exp_dt = from_iso(p.get("expires_at"))
        is_expired = exp_dt is not None and exp_dt <= now
        review_status = "Expired" if is_expired else p["review_status"]

        reminder_ts = p.get("reminder_sent_at") or p.get("reminder_scheduled_at")
        rows.append(
            {
                "Patient email": p["email"],
                "Registration timestamp": format_dubai_time(p.get("registered_at")),
                "First email status": p["first_email_status"],
                "First email timestamp": format_dubai_time(p.get("first_email_sent_at")),
                "Reminder status": p["reminder_status"],
                "Reminder timestamp": format_dubai_time(reminder_ts),
                "Review completion status": review_status,
                "Completion timestamp": format_dubai_time(p.get("completed_at")),
            }
        )

    columns = [
        "Patient email",
        "Registration timestamp",
        "First email status",
        "First email timestamp",
        "Reminder status",
        "Reminder timestamp",
        "Review completion status",
        "Completion timestamp",
    ]
    return pd.DataFrame(rows, columns=columns)


def generate_excel_report(patients: List[Dict[str, Any]]) -> bytes:
    """Generate an Excel (.xlsx) workbook in memory with conditional formatting."""
    df = build_tracking_dataframe(patients)
    buffer = BytesIO()

    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Patient Reviews", index=False, startrow=2)
        ws = writer.sheets["Patient Reviews"]

        # Title & Retention Notice Banner
        generated_str = format_dubai_time(utc_now().isoformat())
        ws["A1"] = (
            f"Thumbay Dental Hospital – Google Review Tracking Report "
            f"(Generated: {generated_str} Asia/Dubai | 7-Day Retention Policy Applies)"
        )
        ws["A1"].font = Font(bold=True, size=11, color="0B4F6C")
        ws.merge_cells("A1:H1")

        # Header styling (Row 3)
        header_fill = PatternFill(start_color="0B4F6C", end_color="0B4F6C", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        for col_idx in range(1, 9):
            cell = ws.cell(row=3, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        # Direct cell styling for immediate visual clarity + Excel conditional formatting rules
        status_cols = [3, 5, 7]  # First email status, Reminder status, Review completion status
        max_row = max(3 + len(df), 4)

        for row_idx in range(4, 4 + len(df)):
            for col_idx in status_cols:
                cell = ws.cell(row=row_idx, column=col_idx)
                val = str(cell.value or "")
                if val in STATUS_FILLS:
                    cell.fill = STATUS_FILLS[val]
                cell.alignment = Alignment(horizontal="center", vertical="center")

        # Add OpenPyXL Conditional Formatting rules across status columns
        for col_idx in status_cols:
            col_letter = get_column_letter(col_idx)
            cell_range = f"{col_letter}4:{col_letter}{max_row}"
            ws.conditional_formatting.add(
                cell_range,
                CellIsRule(operator="equal", formula=['"Completed"'], fill=STATUS_FILLS["Completed"]),
            )
            ws.conditional_formatting.add(
                cell_range,
                CellIsRule(operator="equal", formula=['"Pending"'], fill=STATUS_FILLS["Pending"]),
            )
            ws.conditional_formatting.add(
                cell_range,
                CellIsRule(operator="equal", formula=['"Failed"'], fill=STATUS_FILLS["Failed"]),
            )
            ws.conditional_formatting.add(
                cell_range,
                CellIsRule(operator="equal", formula=['"Expired"'], fill=STATUS_FILLS["Expired"]),
            )

        # Auto-fit column widths
        for col_idx in range(1, 9):
            col_letter = get_column_letter(col_idx)
            max_len = len(str(ws.cell(row=3, column=col_idx).value or ""))
            for r in range(4, 4 + len(df)):
                val_len = len(str(ws.cell(row=r, column=col_idx).value or ""))
                if val_len > max_len:
                    max_len = val_len
            ws.column_dimensions[col_letter].width = min(max_len + 5, 40)

        ws.freeze_panes = "A4"

    buffer.seek(0)
    return buffer.getvalue()
