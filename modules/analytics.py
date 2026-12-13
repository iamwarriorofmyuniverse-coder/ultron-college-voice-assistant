"""Dataset analytics, data quality reporting, and Plotly visualizations for ULTRON."""

from __future__ import annotations

from collections import Counter
from typing import Any, Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from database.db_manager import DatabaseManager


def compute_dataset_analytics(
    db: DatabaseManager,
    *,
    allowed_departments: Optional[list[str]] = None,
    include_emails: bool = True,
) -> dict[str, Any]:
    """Compute strictly factual analytics from actual SQLite student records."""
    students = db.list_students(
        include_inactive=False,
        allowed_departments=allowed_departments or None,
    )
    latest_import = db.get_latest_import()
    dataset_complete_confirmed = db.is_dataset_complete_confirmed()

    total_students = len(students)
    reg_nos = [s["reg_no"].strip() for s in students if s.get("reg_no")]
    emails = [s["college_email"].strip().lower() for s in students if s.get("college_email")]

    reg_counts = Counter(r.upper() for r in reg_nos)
    email_counts = Counter(emails)
    duplicate_reg_nos_in_db = sorted([r for r, c in reg_counts.items() if c > 1])
    duplicate_emails_in_db = sorted([e for e, c in email_counts.items() if c > 1])

    dept_counter = Counter(s["department"] for s in students if s.get("department"))
    college_counter = Counter(s["college"] for s in students if s.get("college"))
    course_counter = Counter(s.get("course_name") or "Generative AI" for s in students)
    start_date_counter = Counter(s["start_date"] for s in students if s.get("start_date"))
    end_date_counter = Counter(s["end_date"] for s in students if s.get("end_date"))

    required_fields = (
        "name",
        "reg_no",
        "college_email",
        "start_date",
        "end_date",
        "department",
        "college",
    )
    missing_by_field: dict[str, int] = {f: 0 for f in required_fields}
    for s in students:
        for f in required_fields:
            if not str(s.get(f) or "").strip():
                missing_by_field[f] += 1

    total_missing_cells_in_db = sum(missing_by_field.values())
    dept_dist = [{"Department": k, "Count": v} for k, v in dept_counter.most_common()]
    college_dist = [{"College": k, "Count": v} for k, v in college_counter.most_common()]
    course_dist = [{"Course": k, "Count": v} for k, v in course_counter.most_common()]
    start_dist = [{"Start Date": k, "Count": v} for k, v in sorted(start_date_counter.items())]
    end_dist = [{"End Date": k, "Count": v} for k, v in sorted(end_date_counter.items())]

    single_department_only = len(dept_dist) == 1
    scope_notice = (
        "Administrator confirmed this workbook represents the complete college dataset."
        if dataset_complete_confirmed
        else (
            f"Dataset Scope Note: These {total_students} records represent the imported workbook "
            f"({latest_import['filename'] if latest_import else 'active dataset'}). "
            "They do not represent the entire college unless confirmed by an administrator."
        )
    )
    department_notice = (
        f"Note: The current dataset contains only one department ({dept_dist[0]['Department']})."
        if single_department_only
        else f"The current dataset spans {len(dept_dist)} departments."
    )

    sanitized_students = []
    for s in students:
        row = dict(s)
        if not include_emails:
            row["college_email"] = "[Restricted]"
        sanitized_students.append(row)

    return {
        "total_students": total_students,
        "unique_reg_no_count": len(set(r.upper() for r in reg_nos)),
        "unique_email_count": len(set(emails)),
        "department_distribution": dept_dist,
        "college_distribution": college_dist,
        "course_distribution": course_dist,
        "start_date_distribution": start_dist,
        "end_date_distribution": end_dist,
        "single_department_only": single_department_only,
        "department_notice": department_notice,
        "dataset_complete_confirmed": dataset_complete_confirmed,
        "scope_notice": scope_notice,
        "duplicate_reg_nos_in_db": duplicate_reg_nos_in_db,
        "duplicate_emails_in_db": duplicate_emails_in_db,
        "missing_by_field": missing_by_field,
        "total_missing_cells_in_db": total_missing_cells_in_db,
        "latest_import": latest_import,
        "students": sanitized_students,
    }


def _apply_ultron_plotly_theme(fig: go.Figure, title: str) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(color="#00e5ff", size=15)),
        paper_bgcolor="rgba(6, 11, 24, 0.0)",
        plot_bgcolor="rgba(10, 18, 38, 0.65)",
        font=dict(color="#dbeafe", family="Inter, Segoe UI, sans-serif"),
        margin=dict(l=24, r=24, t=48, b=28),
        xaxis=dict(gridcolor="rgba(0, 229, 255, 0.12)", zerolinecolor="rgba(0, 229, 255, 0.2)"),
        yaxis=dict(gridcolor="rgba(0, 229, 255, 0.12)", zerolinecolor="rgba(0, 229, 255, 0.2)"),
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color="#cbd5e1")),
    )
    return fig


def build_department_chart(analytics: dict[str, Any]) -> go.Figure:
    data = analytics["department_distribution"] or [{"Department": "No Data", "Count": 0}]
    df = pd.DataFrame(data)
    fig = px.bar(
        df,
        x="Department",
        y="Count",
        text="Count",
        color="Department",
        color_discrete_sequence=["#00e5ff", "#2979ff", "#38bdf8", "#818cf8"],
    )
    fig.update_traces(textposition="outside")
    return _apply_ultron_plotly_theme(fig, "Department-wise Student Distribution")


def build_college_chart(analytics: dict[str, Any]) -> go.Figure:
    data = analytics["college_distribution"] or [{"College": "No Data", "Count": 0}]
    df = pd.DataFrame(data)
    fig = px.pie(
        df,
        names="College",
        values="Count",
        hole=0.55,
        color_discrete_sequence=["#00e5ff", "#2979ff", "#0ea5e9"],
    )
    fig.update_traces(textinfo="value+percent", textfont=dict(color="#ffffff"))
    return _apply_ultron_plotly_theme(fig, "College-wise Distribution")


def build_date_distribution_chart(analytics: dict[str, Any]) -> go.Figure:
    rows = []
    for item in analytics["start_date_distribution"]:
        rows.append({"Date": item["Start Date"], "Count": item["Count"], "Type": "Start Date"})
    for item in analytics["end_date_distribution"]:
        rows.append({"Date": item["End Date"], "Count": item["Count"], "Type": "End Date"})
    if not rows:
        rows = [{"Date": "N/A", "Count": 0, "Type": "None"}]
    df = pd.DataFrame(rows)
    fig = px.bar(
        df,
        x="Date",
        y="Count",
        color="Type",
        barmode="group",
        text="Count",
        color_discrete_map={"Start Date": "#00e5ff", "End Date": "#2979ff", "None": "#64748b"},
    )
    fig.update_traces(textposition="outside")
    return _apply_ultron_plotly_theme(fig, "Recorded Start & End Date Distribution")
