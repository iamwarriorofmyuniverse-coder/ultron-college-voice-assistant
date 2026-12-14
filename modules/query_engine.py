"""Parameterized SQLite query engine driven by validated structured query plans."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from database.db_manager import DatabaseManager
from modules.analytics import compute_dataset_analytics
from modules.permission_engine import PermissionDecision


@dataclass
class QueryPlan:
    intent: str
    requested_fields: list[str] = field(default_factory=list)
    target_reg_no: Optional[str] = None
    target_name: Optional[str] = None
    department_filter: Optional[str] = None
    unavailable_topic: Optional[str] = None
    needs_gemini_summary: bool = False


def _canonicalize_department_query(raw_dept: Optional[str], db: DatabaseManager) -> Optional[str]:
    """Resolve shorthand like 'AIDS' or 'AI & DS' to matching stored department names."""
    if not raw_dept:
        return None
    cleaned = re.sub(r"[^a-z0-9]+", " ", raw_dept.lower()).strip()
    students = db.list_students(include_inactive=False)
    departments = sorted({s["department"] for s in students if s.get("department")})
    for dept in departments:
        norm_dept = re.sub(r"[^a-z0-9]+", " ", dept.lower()).strip()
        if cleaned == norm_dept or cleaned in norm_dept:
            return dept
        if cleaned in {"aids", "ai ds", "ai and ds", "btech aids", "b tech aids"} and (
            "ai" in norm_dept and "ds" in norm_dept
        ):
            return dept
    return raw_dept.strip()


def _format_student_record(
    student: dict[str, Any],
    *,
    include_email: bool = True,
) -> dict[str, Any]:
    record = {
        "Name": student["name"],
        "Reg no": student["reg_no"],
        "College G-mail id": student["college_email"] if include_email else "[Restricted]",
        "start date": student["start_date"],
        "End date": student["end_date"],
        "Department": student["department"],
        "College": student["college"],
        "Course": student.get("course_name") or "Generative AI",
    }
    extras = student.get("extra_attributes") or {}
    if isinstance(extras, dict):
        for k, v in extras.items():
            record[k] = v
    return record


class QueryEngine:
    """Executes authorized, parameterized database queries and builds factual result payloads."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def execute(
        self,
        *,
        plan: QueryPlan,
        decision: PermissionDecision,
        user_context: dict[str, Any],
    ) -> dict[str, Any]:
        """Run the predefined parameterized SQLite query corresponding to a validated QueryPlan."""
        if not decision.allowed:
            return {
                "ok": False,
                "intent": plan.intent,
                "error": decision.reason,
                "data": None,
                "local_answer": decision.reason,
                "is_personal": True,
            }

        user = user_context.get("user") or {}
        role = user.get("role")
        allowed_depts = list(decision.allowed_departments) if decision.allowed_departments else None

        # ------------------------------------------------------------------
        # Informational / Refusal / Help
        # ------------------------------------------------------------------
        if plan.intent == "GREETING_OR_HELP":
            name = user.get("full_name") or "User"
            if role == "student":
                msg = (
                    f"Hello {name}. I am ULTRON, your college assistant. "
                    "You can ask me for your register number, college email, department, "
                    "course (Generative AI), college name, start date, end date, or your complete profile."
                )
            elif role == "staff":
                msg = (
                    f"Hello {name}. I am ULTRON. Depending on your authorized permissions, "
                    "you can ask about student counts, department statistics, student searches by register number or name, "
                    "student lists, college details, and course information."
                )
            else:
                msg = (
                    f"Hello {name}. I am ULTRON in Administrator mode. "
                    "You can query total counts, complete student records, data quality (duplicates/missing values), "
                    "latest Excel import details, report exports, or upload updated workbooks."
                )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"role": role},
                "local_answer": msg,
                "is_personal": True,
            }

        if plan.intent == "OUT_OF_SCOPE_OR_UNAVAILABLE":
            topic = plan.unavailable_topic or "that attribute"
            msg = (
                f"I cannot provide information about {topic} because it is not recorded in the ULTRON student database. "
                "Recorded fields are limited to: Name, Reg no, College G-mail id, start date, End date, Department, College, and Course (Generative AI)."
            )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"unavailable_topic": topic},
                "local_answer": msg,
                "is_personal": True,
            }

        # ------------------------------------------------------------------
        # Personal student queries (formatted strictly locally from SQLite)
        # ------------------------------------------------------------------
        if role == "student" and decision.self_only_student_id:
            student = self.db.get_student_by_id(decision.self_only_student_id)
            if not student:
                return {
                    "ok": False,
                    "intent": plan.intent,
                    "error": "Your student record could not be located.",
                    "data": None,
                    "local_answer": "Your student record could not be located. Please contact an administrator.",
                    "is_personal": True,
                }

            formatted = _format_student_record(student, include_email=True)

            if plan.intent == "GET_COLLEGE_INFO":
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": {"College": student["college"]},
                    "local_answer": f"You belong to {student['college']}.",
                    "is_personal": True,
                }

            if plan.intent == "GET_COURSE_INFO":
                course = student.get("course_name") or "Generative AI"
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": {"Course": course},
                    "local_answer": f"Your recorded course is {course}.",
                    "is_personal": True,
                }

            if plan.intent == "GET_OWN_FIELD" and plan.requested_fields:
                field_phrases = []
                selected_data = {}
                label_map = {
                    "name": ("name", student["name"]),
                    "reg_no": ("register number", student["reg_no"]),
                    "college_email": ("college email", student["college_email"]),
                    "start_date": ("recorded start date", student["start_date"]),
                    "end_date": ("recorded end date", student["end_date"]),
                    "department": ("department", student["department"]),
                    "college": ("college", student["college"]),
                    "course_name": ("course", student.get("course_name") or "Generative AI"),
                }
                for f in plan.requested_fields:
                    if f in label_map:
                        label, val = label_map[f]
                        selected_data[label] = val
                        field_phrases.append(f"Your {label} is {val}.")
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": selected_data,
                    "local_answer": " ".join(field_phrases),
                    "is_personal": True,
                }

            # GET_OWN_PROFILE or self-search
            profile_lines = [
                f"**Name:** {formatted['Name']}",
                f"**Register Number:** {formatted['Reg no']}",
                f"**College Email:** {formatted['College G-mail id']}",
                f"**Department:** {formatted['Department']}",
                f"**College:** {formatted['College']}",
                f"**Course:** {formatted['Course']}",
                f"**Start Date:** {formatted['start date']}",
                f"**End Date:** {formatted['End date']}",
            ]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": formatted,
                "local_answer": "Here is your verified student profile:\n\n" + "\n".join(f"- {l}" for l in profile_lines),
                "is_personal": True,
            }

        # ------------------------------------------------------------------
        # Staff / Admin queries
        # ------------------------------------------------------------------
        if plan.intent in {"GET_OWN_PROFILE", "GET_OWN_FIELD"}:
            if "course_name" in plan.requested_fields:
                analytics = compute_dataset_analytics(
                    self.db,
                    allowed_departments=allowed_depts,
                    include_emails=decision.can_view_emails,
                )
                courses = analytics["course_distribution"]
                summary = "; ".join(f"{c['Course']} ({c['Count']} students)" for c in courses) or "Generative AI"
                return {
                    "ok": True,
                    "intent": "GET_COURSE_INFO",
                    "data": {"course_distribution": courses},
                    "local_answer": f"Recorded course information: {summary}.",
                    "is_personal": False,
                }
            if "department" in plan.requested_fields:
                analytics = compute_dataset_analytics(
                    self.db,
                    allowed_departments=allowed_depts,
                    include_emails=decision.can_view_emails,
                )
                dept_dist = analytics["department_distribution"]
                parts = [f"{d['Department']}: {d['Count']} students" for d in dept_dist]
                return {
                    "ok": True,
                    "intent": "GET_DEPARTMENT_STATS",
                    "data": {"department_distribution": dept_dist},
                    "local_answer": f"Department breakdown: {'; '.join(parts)}. {analytics['department_notice']}",
                    "is_personal": False,
                }
            if "college" in plan.requested_fields:
                analytics = compute_dataset_analytics(
                    self.db,
                    allowed_departments=allowed_depts,
                    include_emails=decision.can_view_emails,
                )
                colleges = analytics["college_distribution"]
                summary = "; ".join(f"{c['College']} ({c['Count']} students)" for c in colleges) or "No college records found."
                return {
                    "ok": True,
                    "intent": "GET_COLLEGE_INFO",
                    "data": {"college_distribution": colleges},
                    "local_answer": f"Recorded college information: {summary}.",
                    "is_personal": False,
                }
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "Name": user.get("full_name"),
                    "Email": user.get("email"),
                    "Role": role,
                },
                "local_answer": f"You are signed in as {user.get('full_name')} ({user.get('email')}) with role {role.upper()}.",
                "is_personal": True,
            }

        if plan.intent == "GET_TOTAL_COUNT" and not plan.department_filter:
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            total = analytics["total_students"]
            dept_info = analytics["department_distribution"]
            dept_summary = (
                f"All {total} records belong to {dept_info[0]['Department']}."
                if len(dept_info) == 1
                else f"Records span {len(dept_info)} departments."
            )
            local_answer = (
                f"There are {total} active student records in the database. {dept_summary} "
                f"{analytics['scope_notice']}"
            )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "total_students": total,
                    "department_distribution": dept_info,
                    "dataset_complete_confirmed": analytics["dataset_complete_confirmed"],
                    "scope_notice": analytics["scope_notice"],
                },
                "local_answer": local_answer,
                "is_personal": False,
            }

        if plan.intent == "GET_UNIQUE_REG_COUNT":
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            u_count = analytics["unique_reg_no_count"]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "unique_reg_no_count": u_count,
                    "total_students": analytics["total_students"],
                },
                "local_answer": (
                    f"There are {u_count} unique register numbers across {analytics['total_students']} active student records."
                ),
                "is_personal": False,
            }

        if plan.intent == "GET_DEPARTMENT_STATS" or (plan.intent == "GET_TOTAL_COUNT" and plan.department_filter):
            resolved_dept = _canonicalize_department_query(plan.department_filter, self.db)
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            dept_dist = analytics["department_distribution"]
            if resolved_dept:
                matched = [
                    d for d in dept_dist if d["Department"].strip().lower() == resolved_dept.strip().lower()
                ]
                if matched:
                    cnt = matched[0]["Count"]
                    dept_name = matched[0]["Department"]
                    answer = f"There are {cnt} students in the {dept_name} department. {analytics['department_notice']}"
                else:
                    answer = (
                        f"No student records were found for department '{plan.department_filter}'. "
                        f"{analytics['department_notice']}"
                    )
            else:
                parts = [f"{d['Department']}: {d['Count']} students" for d in dept_dist]
                answer = (
                    f"Department breakdown: {'; '.join(parts)}. {analytics['department_notice']} "
                    f"{analytics['scope_notice']}"
                )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "requested_department": resolved_dept,
                    "department_distribution": dept_dist,
                    "single_department_only": analytics["single_department_only"],
                    "scope_notice": analytics["scope_notice"],
                },
                "local_answer": answer,
                "is_personal": False,
            }

        if plan.intent == "GET_COLLEGE_INFO":
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            colleges = analytics["college_distribution"]
            summary = "; ".join(f"{c['College']} ({c['Count']} students)" for c in colleges) or "No college records found."
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"college_distribution": colleges},
                "local_answer": f"Recorded college information: {summary}.",
                "is_personal": False,
            }

        if plan.intent == "GET_COURSE_INFO":
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            courses = analytics["course_distribution"]
            summary = "; ".join(f"{c['Course']} ({c['Count']} students)" for c in courses) or "Generative AI"
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"course_distribution": courses},
                "local_answer": f"Recorded course information: {summary}.",
                "is_personal": False,
            }

        if plan.intent == "GET_DATE_DISTRIBUTION":
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            starts = ", ".join(f"{x['Start Date']} ({x['Count']})" for x in analytics["start_date_distribution"])
            ends = ", ".join(f"{x['End Date']} ({x['Count']})" for x in analytics["end_date_distribution"])
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "start_date_distribution": analytics["start_date_distribution"],
                    "end_date_distribution": analytics["end_date_distribution"],
                },
                "local_answer": f"Start dates: {starts or 'N/A'}. End dates: {ends or 'N/A'}.",
                "is_personal": False,
            }

        if plan.intent == "LIST_STUDENT_NAMES":
            resolved_dept = _canonicalize_department_query(plan.department_filter, self.db)
            students = self.db.list_students(
                include_inactive=False,
                department=resolved_dept if resolved_dept and not allowed_depts else None,
                allowed_departments=allowed_depts,
            )
            names = [f"{i}. {s['name']} ({s['reg_no']})" for i, s in enumerate(students, start=1)]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"count": len(students), "names": [s["name"] for s in students]},
                "local_answer": (
                    f"Showing all {len(students)} student names:\n\n" + "\n".join(names)
                    if names
                    else "No student records found."
                ),
                "is_personal": False,
            }

        if plan.intent == "LIST_STUDENT_RECORDS":
            resolved_dept = _canonicalize_department_query(plan.department_filter, self.db)
            students = self.db.list_students(
                include_inactive=False,
                department=resolved_dept if resolved_dept and not allowed_depts else None,
                allowed_departments=allowed_depts,
            )
            formatted_rows = [
                _format_student_record(s, include_email=decision.can_view_emails) for s in students
            ]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"count": len(formatted_rows), "records": formatted_rows},
                "table_records": formatted_rows,
                "local_answer": (
                    f"Retrieved {len(formatted_rows)} authorized student records."
                    + ("" if decision.can_view_emails else " (Email column restricted by admin permissions.)")
                ),
                "is_personal": False,
            }

        if plan.intent == "SEARCH_STUDENT_BY_REG_NO":
            reg_query = (plan.target_reg_no or "").strip()
            if not reg_query:
                return {
                    "ok": False,
                    "intent": plan.intent,
                    "error": "Please specify a register number to search.",
                    "data": None,
                    "local_answer": "Please specify the register number you would like me to look up.",
                    "is_personal": False,
                }
            student = self.db.get_student_by_reg_no(reg_query)
            if (not student or not student.get("is_active")) and reg_query.isdigit() and 1 <= len(reg_query) <= 4:
                candidates: list[dict[str, Any]] = []
                if len(reg_query) <= 3:
                    candidates = self.db.find_students_by_reg_suffix(
                        reg_query.zfill(3),
                        allowed_departments=allowed_depts,
                    )
                if not candidates:
                    candidates = self.db.find_students_by_reg_suffix(
                        reg_query,
                        allowed_departments=allowed_depts,
                    )
                if len(candidates) == 1:
                    student = candidates[0]
                elif len(candidates) > 1:
                    formatted_matches = [
                        _format_student_record(s, include_email=decision.can_view_emails)
                        for s in candidates
                    ]
                    summary_lines = [
                        f"- **{r['Name']}** (`{r['Reg no']}`) — {r['Department']}"
                        for r in formatted_matches
                    ]
                    return {
                        "ok": True,
                        "intent": plan.intent,
                        "data": {"found": True, "count": len(formatted_matches), "records": formatted_matches},
                        "table_records": formatted_matches,
                        "local_answer": (
                            f"Found {len(formatted_matches)} student(s) whose register number ends with `{reg_query}`:\n\n"
                            + "\n".join(summary_lines)
                        ),
                        "is_personal": False,
                    }

            if not student or not student.get("is_active"):
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": {"found": False, "reg_no": reg_query},
                    "local_answer": f"No active student record was found with register number {reg_query}.",
                    "is_personal": False,
                }
            if allowed_depts and student["department"].strip().lower() not in {d.strip().lower() for d in allowed_depts}:
                return {
                    "ok": False,
                    "intent": plan.intent,
                    "error": "That student is outside your authorized department scope.",
                    "data": None,
                    "local_answer": "Access denied. That student is outside your authorized department scope.",
                    "is_personal": False,
                }
            formatted = _format_student_record(student, include_email=decision.can_view_emails)
            lines = [f"- **{k}:** {v}" for k, v in formatted.items()]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"found": True, "record": formatted},
                "table_records": [formatted],
                "local_answer": f"Found student record for register number {formatted['Reg no']}:\n\n" + "\n".join(lines),
                "is_personal": False,
            }

        if plan.intent == "SEARCH_STUDENT_BY_NAME":
            name_query = (plan.target_name or "").strip()
            if not name_query:
                return {
                    "ok": False,
                    "intent": plan.intent,
                    "error": "Please specify a student name to search.",
                    "data": None,
                    "local_answer": "Please provide the student name you want me to search for.",
                    "is_personal": False,
                }
            matches = self.db.list_students(
                include_inactive=False,
                allowed_departments=allowed_depts,
                search=name_query,
            )
            formatted_matches = [
                _format_student_record(s, include_email=decision.can_view_emails) for s in matches
            ]
            if not formatted_matches:
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": {"found": False, "count": 0, "query": name_query},
                    "local_answer": f"No student matching '{name_query}' was found in the database.",
                    "is_personal": False,
                }
            summary_lines = [
                f"- **{r['Name']}** (`{r['Reg no']}`) — {r['Department']}, {r['College G-mail id']}"
                for r in formatted_matches
            ]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"found": True, "count": len(formatted_matches), "records": formatted_matches},
                "table_records": formatted_matches,
                "local_answer": f"Found {len(formatted_matches)} matching student(s) for '{name_query}':\n\n" + "\n".join(summary_lines),
                "is_personal": False,
            }

        if plan.intent == "CHECK_DUPLICATES_AND_MISSING":
            analytics = compute_dataset_analytics(
                self.db,
                allowed_departments=allowed_depts,
                include_emails=decision.can_view_emails,
            )
            latest = analytics["latest_import"]
            dup_db = len(analytics["duplicate_reg_nos_in_db"])
            miss_db = analytics["total_missing_cells_in_db"]
            import_dup = latest["duplicate_count"] if latest else 0
            import_miss = latest["missing_value_count"] if latest else 0
            answer = (
                f"Data Quality Summary: In the active SQLite database ({analytics['total_students']} records), "
                f"there are {dup_db} duplicate register numbers and {miss_db} missing required values. "
                f"In the latest Excel import ({latest['filename'] if latest else 'N/A'}), "
                f"detected duplicates = {import_dup}, missing cells = {import_miss}."
            )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {
                    "db_duplicates": dup_db,
                    "db_missing_cells": miss_db,
                    "latest_import_duplicates": import_dup,
                    "latest_import_missing_cells": import_miss,
                },
                "local_answer": answer,
                "is_personal": False,
            }

        if plan.intent == "GET_LATEST_IMPORT_INFO":
            latest = self.db.get_latest_import()
            if not latest:
                return {
                    "ok": True,
                    "intent": plan.intent,
                    "data": None,
                    "local_answer": "No Excel import history records exist yet.",
                    "is_personal": False,
                }
            answer = (
                f"Latest Excel Import (#{latest['id']}): File `{latest['filename']}` (Sheet: `{latest['sheet_name']}`), "
                f"Course: {latest['course_name']}, Total rows processed: {latest['total_rows']}, "
                f"New: {latest['new_count']}, Updated: {latest['updated_count']}, Unchanged: {latest['unchanged_count']}, "
                f"Duplicates: {latest['duplicate_count']}, Missing cells: {latest['missing_value_count']}, "
                f"Imported at: {latest['imported_at']}."
            )
            return {
                "ok": True,
                "intent": plan.intent,
                "data": latest,
                "local_answer": answer,
                "is_personal": False,
            }

        if plan.intent == "ADMIN_UPLOAD_GUIDANCE":
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"tab": "Excel Upload & Sync"},
                "local_answer": (
                    "To upload an updated student database, open the **Excel Upload & Sync** tab in your Administrator Dashboard, "
                    "select the `.xlsx` file and worksheet, verify the detected columns, review the New/Modified/Duplicate diff summary, "
                    "and click **Confirm & Import Records**."
                ),
                "is_personal": True,
            }

        if plan.intent == "ADMIN_EXPORT_REPORT":
            students = self.db.list_students(include_inactive=False, allowed_departments=allowed_depts)
            formatted_rows = [
                _format_student_record(s, include_email=decision.can_view_emails) for s in students
            ]
            return {
                "ok": True,
                "intent": plan.intent,
                "data": {"export_ready": True, "record_count": len(formatted_rows)},
                "table_records": formatted_rows,
                "export_records": formatted_rows,
                "local_answer": (
                    f"Prepared {len(formatted_rows)} authorized student records for report export. "
                    "Use the CSV/Excel download buttons below or in your dashboard Reports section."
                ),
                "is_personal": False,
            }

        return {
            "ok": False,
            "intent": plan.intent,
            "error": "Unhandled query intent.",
            "data": None,
            "local_answer": "I could not process that request.",
            "is_personal": True,
        }
