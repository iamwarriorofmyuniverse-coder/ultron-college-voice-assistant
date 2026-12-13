"""Role-based and attribute-level permission enforcement for ULTRON."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from database.db_manager import DatabaseManager

# Predefined structured intents — Gemini NEVER generates arbitrary SQL.
VALID_INTENTS: frozenset[str] = frozenset(
    {
        "GET_OWN_PROFILE",
        "GET_OWN_FIELD",
        "GET_TOTAL_COUNT",
        "GET_UNIQUE_REG_COUNT",
        "GET_DEPARTMENT_STATS",
        "GET_COLLEGE_INFO",
        "GET_COURSE_INFO",
        "GET_DATE_DISTRIBUTION",
        "LIST_STUDENT_NAMES",
        "LIST_STUDENT_RECORDS",
        "SEARCH_STUDENT_BY_REG_NO",
        "SEARCH_STUDENT_BY_NAME",
        "CHECK_DUPLICATES_AND_MISSING",
        "GET_LATEST_IMPORT_INFO",
        "ADMIN_UPLOAD_GUIDANCE",
        "ADMIN_EXPORT_REPORT",
        "OUT_OF_SCOPE_OR_UNAVAILABLE",
        "UNAUTHORIZED_REQUEST",
        "GREETING_OR_HELP",
    }
)

VALID_STUDENT_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "reg_no",
        "college_email",
        "start_date",
        "end_date",
        "department",
        "college",
        "course_name",
    }
)


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str
    can_view_emails: bool = False
    allowed_departments: tuple[str, ...] = ()
    self_only_student_id: Optional[int] = None


class PermissionEngine:
    """Backend authorization validator enforced before any SQLite query executes."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def authorize_intent(
        self,
        *,
        user_context: dict[str, Any],
        intent: str,
        target_reg_no: Optional[str] = None,
        target_name: Optional[str] = None,
        requested_fields: Optional[list[str]] = None,
        input_mode: str = "text",
    ) -> PermissionDecision:
        """Strictly authorize a structured query intent using authenticated session state."""
        user = (user_context or {}).get("user") or {}
        role = user.get("role")
        user_id = user.get("id")
        email = user.get("email")

        if not user or not user.get("is_active") or role not in {"student", "staff", "admin"}:
            self._log_denial(user_id, email, role, intent, "Unauthenticated or inactive user.")
            return PermissionDecision(False, "Authentication required. Your session is inactive or invalid.")

        if intent not in VALID_INTENTS:
            self._log_denial(user_id, email, role, intent, "Unknown query intent.")
            return PermissionDecision(False, "Unsupported query intent.")

        if requested_fields:
            invalid = [f for f in requested_fields if f not in VALID_STUDENT_FIELDS]
            if invalid:
                self._log_denial(
                    user_id,
                    email,
                    role,
                    intent,
                    f"Requested invalid or unrecorded fields: {', '.join(invalid)}",
                )
                return PermissionDecision(
                    False,
                    f"Requested attribute(s) {', '.join(invalid)} are not part of the verified database schema.",
                )

        if intent in {"GREETING_OR_HELP", "OUT_OF_SCOPE_OR_UNAVAILABLE"}:
            return PermissionDecision(True, "Informational response allowed.")

        if intent == "UNAUTHORIZED_REQUEST":
            self._log_denial(user_id, email, role, intent, "Request flagged as unauthorized.")
            return PermissionDecision(
                False,
                "Access denied. You do not have permission to view that information.",
            )

        # ------------------------------------------------------------------
        # ADMINISTRATOR
        # ------------------------------------------------------------------
        if role == "admin":
            return PermissionDecision(
                allowed=True,
                reason="Administrator full authorized access.",
                can_view_emails=True,
                allowed_departments=(),
            )

        # ------------------------------------------------------------------
        # STUDENT — strictly isolated to their own linked record
        # ------------------------------------------------------------------
        if role == "student":
            student_profile = user_context.get("student_profile")
            if not student_profile:
                self._log_denial(user_id, email, role, intent, "Student profile not linked.")
                return PermissionDecision(
                    False,
                    "No verified student profile is linked to your account. Contact an administrator.",
                )

            own_reg = str(student_profile["reg_no"]).strip().upper()
            own_name = str(student_profile["name"]).strip().lower()
            own_id = int(student_profile["id"])

            if intent in {"GET_OWN_PROFILE", "GET_OWN_FIELD"}:
                return PermissionDecision(
                    allowed=True,
                    reason="Student accessing own profile.",
                    can_view_emails=True,
                    self_only_student_id=own_id,
                )

            if intent in {"GET_COLLEGE_INFO", "GET_COURSE_INFO"}:
                # Allowed only as own record context (student's own college/course)
                return PermissionDecision(
                    allowed=True,
                    reason="Student accessing own college/course record.",
                    can_view_emails=True,
                    self_only_student_id=own_id,
                )

            if intent == "SEARCH_STUDENT_BY_REG_NO" and target_reg_no:
                if target_reg_no.strip().upper() == own_reg:
                    return PermissionDecision(
                        allowed=True,
                        reason="Student queried own register number.",
                        can_view_emails=True,
                        self_only_student_id=own_id,
                    )
                self._log_denial(
                    user_id,
                    email,
                    role,
                    intent,
                    f"Student attempted to access register number {target_reg_no}.",
                )
                return PermissionDecision(
                    False,
                    "Access denied. Students can only view their own profile and cannot access other students' records.",
                )

            if intent == "SEARCH_STUDENT_BY_NAME" and target_name:
                cleaned = target_name.strip().lower()
                if cleaned and (cleaned == own_name or cleaned in own_name):
                    return PermissionDecision(
                        allowed=True,
                        reason="Student queried own name.",
                        can_view_emails=True,
                        self_only_student_id=own_id,
                    )
                self._log_denial(
                    user_id,
                    email,
                    role,
                    intent,
                    f"Student attempted to search for another student '{target_name}'.",
                )
                return PermissionDecision(
                    False,
                    "Access denied. Students can only view their own personal record.",
                )

            # Deny dataset-wide lists, counts, admin imports, exports, or other students' data
            self._log_denial(
                user_id,
                email,
                role,
                intent,
                f"Student role attempted restricted intent '{intent}'.",
            )
            return PermissionDecision(
                False,
                "Access denied. Your Student role only allows querying your own student profile, register number, college email, department, course, college, and recorded dates.",
            )

        # ------------------------------------------------------------------
        # STAFF — configurable per-user permissions assigned by Admin
        # ------------------------------------------------------------------
        perms = user_context.get("staff_permissions") or self.db.get_staff_permissions(int(user_id))
        allowed_depts = tuple(perms.get("allowed_departments") or [])
        can_view_emails = bool(perms.get("can_view_emails", True))

        if input_mode == "voice" and not perms.get("can_use_voice", True):
            self._log_denial(user_id, email, role, intent, "Staff voice assistant permission disabled.")
            return PermissionDecision(
                False,
                "Voice assistant access is currently disabled for your staff account by the administrator.",
            )

        staff_intent_perm_map = {
            "GET_TOTAL_COUNT": "can_view_stats",
            "GET_UNIQUE_REG_COUNT": "can_view_stats",
            "GET_DEPARTMENT_STATS": "can_view_stats",
            "GET_COLLEGE_INFO": "can_view_stats",
            "GET_COURSE_INFO": "can_view_stats",
            "GET_DATE_DISTRIBUTION": "can_view_stats",
            "CHECK_DUPLICATES_AND_MISSING": "can_view_stats",
            "LIST_STUDENT_NAMES": "can_view_records",
            "LIST_STUDENT_RECORDS": "can_view_records",
            "SEARCH_STUDENT_BY_REG_NO": "can_search_students",
            "SEARCH_STUDENT_BY_NAME": "can_search_students",
            "ADMIN_EXPORT_REPORT": "can_export_reports",
        }

        if intent in {"GET_LATEST_IMPORT_INFO", "ADMIN_UPLOAD_GUIDANCE"}:
            self._log_denial(user_id, email, role, intent, f"Staff attempted admin-only intent '{intent}'.")
            return PermissionDecision(
                False,
                "Access denied. Excel import management and import audit logs are restricted to Administrators.",
            )

        if intent in {"GET_OWN_PROFILE", "GET_OWN_FIELD"}:
            return PermissionDecision(
                allowed=True,
                reason="Staff viewing own account context.",
                can_view_emails=can_view_emails,
                allowed_departments=allowed_depts,
            )

        required_flag = staff_intent_perm_map.get(intent)
        if required_flag and not perms.get(required_flag, False):
            self._log_denial(
                user_id,
                email,
                role,
                intent,
                f"Staff lacks permission '{required_flag}' for '{intent}'.",
            )
            return PermissionDecision(
                False,
                f"Access denied. Your staff account does not currently have the '{required_flag}' permission enabled.",
            )

        return PermissionDecision(
            allowed=True,
            reason=f"Authorized staff access ({required_flag or 'general'}).",
            can_view_emails=can_view_emails,
            allowed_departments=allowed_depts,
        )

    def _log_denial(
        self,
        user_id: Optional[int],
        email: Optional[str],
        role: Optional[str],
        intent: str,
        reason: str,
    ) -> None:
        self.db.log_event(
            action="PERMISSION_DENIED",
            user_id=user_id,
            actor_email=email,
            actor_role=role,
            target=intent,
            status="denied",
            details=reason,
        )
