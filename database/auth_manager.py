"""Role-based authentication, account provisioning, OTP verification, and session manager."""

from __future__ import annotations

import json
import smtplib
from email.message import EmailMessage
from typing import Any, Optional

import config
from database.db_manager import DatabaseManager
from modules.security import (
    generate_invite_code,
    generate_otp,
    generate_session_token,
    hash_password,
    hash_token,
    is_valid_email,
    needs_rehash,
    normalize_email,
    parse_iso_datetime,
    utc_future_iso,
    utc_now,
    utc_now_iso,
    validate_password_strength,
    verify_password,
    verify_token_hash,
)


def _send_email_if_configured(recipient: str, subject: str, body: str) -> bool:
    """Send verification/OTP email if SMTP settings are configured; returns True if sent."""
    if not (config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM_EMAIL or config.SMTP_USER
    msg["To"] = recipient
    msg.set_content(body)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as server:
            if config.SMTP_USE_TLS:
                server.starttls()
            server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        return False


class AuthManager:
    """Manages users, RBAC roles, Argon2 authentication, OTP activation, and sessions."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Bootstrap & queries
    # ------------------------------------------------------------------
    def has_any_admin(self) -> bool:
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
            ).fetchone()
            return bool(row and row["cnt"] > 0)

    def create_initial_admin(self, *, email: str, full_name: str, password: str) -> dict[str, Any]:
        """Create the initial administrator when none exists yet."""
        if self.has_any_admin():
            raise ValueError("An active administrator account already exists.")
        norm_email = normalize_email(email)
        if not is_valid_email(norm_email):
            raise ValueError("Please enter a valid administrator email address.")
        ok, msg = validate_password_strength(password, email=norm_email)
        if not ok:
            raise ValueError(msg)

        now = utc_now_iso()
        pw_hash = hash_password(password)
        with self.db.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (
                    email, full_name, role, password_hash, student_id,
                    is_active, email_verified, must_change_password,
                    failed_attempts, created_at, updated_at
                ) VALUES (?, ?, 'admin', ?, NULL, 1, 1, 0, 0, ?, ?)
                """,
                (norm_email, full_name.strip() or "System Administrator", pw_hash, now, now),
            )
            user_id = int(cursor.lastrowid)

        self.db.log_event(
            action="ADMIN_BOOTSTRAP",
            user_id=user_id,
            actor_email=norm_email,
            actor_role="admin",
            target=norm_email,
            status="success",
            details="Initial administrator account created.",
        )
        return self.get_user_by_id(user_id)  # type: ignore[return-value]

    def ensure_bootstrap_admin_from_env(self) -> Optional[dict[str, Any]]:
        """Bootstrap admin from .env settings if no admin exists yet."""
        if self.has_any_admin():
            return None
        if config.ADMIN_BOOTSTRAP_EMAIL and config.ADMIN_BOOTSTRAP_PASSWORD:
            return self.create_initial_admin(
                email=config.ADMIN_BOOTSTRAP_EMAIL,
                full_name=config.ADMIN_BOOTSTRAP_NAME,
                password=config.ADMIN_BOOTSTRAP_PASSWORD,
            )
        return None

    def get_user_by_id(self, user_id: int) -> Optional[dict[str, Any]]:
        with self.db.get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, email, full_name, role, student_id, is_active,
                       email_verified, must_change_password, failed_attempts,
                       locked_until, last_login_at, created_at, updated_at
                FROM users WHERE id = ?
                """,
                (int(user_id),),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        norm = normalize_email(email)
        with self.db.get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, email, full_name, role, student_id, is_active,
                       email_verified, must_change_password, failed_attempts,
                       locked_until, last_login_at, created_at, updated_at
                FROM users WHERE email = ?
                """,
                (norm,),
            ).fetchone()
            return dict(row) if row else None

    def list_users(self, *, role: Optional[str] = None) -> list[dict[str, Any]]:
        query = """
            SELECT u.id, u.email, u.full_name, u.role, u.student_id, u.is_active,
                   u.email_verified, u.must_change_password, u.failed_attempts,
                   u.locked_until, u.last_login_at, u.created_at, u.updated_at,
                   s.reg_no, s.department, s.college
            FROM users u
            LEFT JOIN students s ON u.student_id = s.id
            WHERE 1=1
        """
        params: list[Any] = []
        if role:
            query += " AND u.role = ?"
            params.append(role)
        query += " ORDER BY u.role ASC, u.full_name ASC"
        with self.db.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Student provisioning & email verification (OTP / invitation)
    # ------------------------------------------------------------------
    def provision_student_invitation(
        self,
        *,
        student_id: int,
        admin_user_id: Optional[int] = None,
        admin_email: Optional[str] = None,
        mode: str = "invite",
    ) -> dict[str, Any]:
        """Provision a student account and issue a one-time invitation code or OTP."""
        student = self.db.get_student_by_id(student_id)
        if not student:
            raise ValueError("Student record not found.")

        email = normalize_email(student["college_email"])
        now = utc_now_iso()
        purpose = "email_otp" if mode == "otp" else "student_invite"
        raw_code = generate_otp(6) if mode == "otp" else generate_invite_code()
        expires_at = (
            utc_future_iso(minutes=config.OTP_TTL_MINUTES)
            if mode == "otp"
            else utc_future_iso(hours=config.INVITE_TTL_HOURS)
        )

        with self.db.get_connection() as conn:
            existing = conn.execute(
                "SELECT id, role FROM users WHERE email = ? OR student_id = ?",
                (email, int(student_id)),
            ).fetchone()
            if existing:
                if existing["role"] != "student":
                    raise ValueError(f"Email {email} is already bound to a non-student account.")
                user_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE users
                    SET email = ?, full_name = ?, student_id = ?, is_active = 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (email, student["name"], int(student_id), now, user_id),
                )
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO users (
                        email, full_name, role, password_hash, student_id,
                        is_active, email_verified, must_change_password,
                        failed_attempts, created_at, updated_at
                    ) VALUES (?, ?, 'student', NULL, ?, 1, 0, 1, 0, ?, ?)
                    """,
                    (email, student["name"], int(student_id), now, now),
                )
                user_id = int(cursor.lastrowid)

            # Revoke previous unused tokens for the same email & purpose
            conn.execute(
                """
                UPDATE verification_tokens
                SET used_at = ?
                WHERE email = ? AND purpose IN ('student_invite', 'email_otp') AND used_at IS NULL
                """,
                (now, email),
            )
            conn.execute(
                """
                INSERT INTO verification_tokens (
                    user_id, email, purpose, token_hash, expires_at, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, email, purpose, hash_token(raw_code), expires_at, admin_user_id, now),
            )

        email_sent = _send_email_if_configured(
            email,
            "ULTRON Student Account Verification",
            (
                f"Hello {student['name']},\n\n"
                f"Your ULTRON student account has been provisioned.\n"
                f"Verification Code: {raw_code}\n"
                f"Expires at (UTC): {expires_at}\n\n"
                "Use the 'Verify & Activate Student Account' tab on ULTRON to verify your college email "
                "and set a secure password."
            ),
        )

        self.db.log_event(
            action="ACCOUNT_PROVISIONED",
            user_id=admin_user_id,
            actor_email=admin_email,
            actor_role="admin",
            target=email,
            status="success",
            details=f"Provisioned student account ({purpose}); smtp_sent={email_sent}",
        )
        return {
            "user_id": user_id,
            "student_id": student_id,
            "email": email,
            "name": student["name"],
            "reg_no": student["reg_no"],
            "purpose": purpose,
            "verification_code": raw_code,
            "expires_at": expires_at,
            "email_sent": email_sent,
        }

    def provision_bulk_students(
        self,
        *,
        admin_user_id: Optional[int] = None,
        admin_email: Optional[str] = None,
        only_unverified: bool = True,
    ) -> list[dict[str, Any]]:
        """Provision invitation codes for all (or unverified) students."""
        students = self.db.list_students(include_inactive=False)
        existing_users = {u["student_id"]: u for u in self.list_users(role="student") if u.get("student_id")}
        provisioned: list[dict[str, Any]] = []
        for student in students:
            user_row = existing_users.get(student["id"])
            if only_unverified and user_row and user_row.get("email_verified"):
                continue
            item = self.provision_student_invitation(
                student_id=student["id"],
                admin_user_id=admin_user_id,
                admin_email=admin_email,
                mode="invite",
            )
            provisioned.append(item)
        return provisioned

    def request_student_otp_via_smtp(self, college_email: str) -> tuple[bool, str]:
        """Send a fresh verification OTP only if the student was provisioned by Admin and SMTP is configured."""
        norm_email = normalize_email(college_email)
        user = self.get_user_by_email(norm_email)
        if not user or user["role"] != "student" or not user["is_active"]:
            return False, "No active provisioned student account found for that email. Contact your administrator."
        if user["email_verified"] and not user["must_change_password"]:
            return False, "This account is already verified. Please log in or use Password Reset."
        if not (config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD):
            return (
                False,
                "SMTP email delivery is not configured on this server. Please enter the invitation/OTP code issued by your administrator.",
            )
        result = self.provision_student_invitation(
            student_id=int(user["student_id"]),
            admin_user_id=None,
            admin_email="system",
            mode="otp",
        )
        if result["email_sent"]:
            return True, "A 6-digit verification OTP has been sent to your college email."
        return False, "Could not send email via SMTP. Use your administrator-issued invitation code."

    def verify_student_activation(
        self,
        *,
        college_email: str,
        verification_code: str,
        new_password: str,
    ) -> tuple[bool, str]:
        """Verify student email ownership via OTP/invitation code and set an Argon2id password."""
        norm_email = normalize_email(college_email)
        code = (verification_code or "").strip()
        if not norm_email or not code:
            return False, "College email and verification code are required."

        user = self.get_user_by_email(norm_email)
        if not user or user["role"] != "student":
            return False, "Invalid email or verification code."
        if not user["is_active"]:
            return False, "This account has been deactivated by an administrator."

        student = self.db.get_student_by_id(int(user["student_id"])) if user.get("student_id") else None
        if not student:
            return False, "No matching student record is linked to this account."

        ok, msg = validate_password_strength(
            new_password,
            email=norm_email,
            reg_no=student["reg_no"],
        )
        if not ok:
            return False, msg

        now = utc_now()
        now_iso = now.isoformat()

        with self.db.get_connection() as conn:
            tokens = conn.execute(
                """
                SELECT * FROM verification_tokens
                WHERE email = ? AND purpose IN ('student_invite', 'email_otp')
                  AND used_at IS NULL
                ORDER BY id DESC
                """,
                (norm_email,),
            ).fetchall()

            matched_token = None
            for tok in tokens:
                exp = parse_iso_datetime(tok["expires_at"])
                if exp is None or exp < now or tok["attempts"] >= 5:
                    continue
                if verify_token_hash(code, tok["token_hash"]):
                    matched_token = tok
                    break
                else:
                    conn.execute(
                        "UPDATE verification_tokens SET attempts = attempts + 1 WHERE id = ?",
                        (tok["id"],),
                    )

            if not matched_token:
                self.db.log_event(
                    action="VERIFICATION_FAILED",
                    user_id=user["id"],
                    actor_email=norm_email,
                    actor_role="student",
                    target=norm_email,
                    status="denied",
                    details="Invalid, expired, or exhausted invitation/OTP code.",
                    conn=conn,
                )
                return False, "Invalid or expired verification code."

            pw_hash = hash_password(new_password)
            conn.execute(
                """
                UPDATE verification_tokens
                SET used_at = ?
                WHERE id = ?
                """,
                (now_iso, matched_token["id"]),
            )
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, email_verified = 1, must_change_password = 0,
                    failed_attempts = 0, locked_until = NULL, updated_at = ?
                WHERE id = ?
                """,
                (pw_hash, now_iso, user["id"]),
            )

        self.db.log_event(
            action="STUDENT_EMAIL_VERIFIED",
            user_id=user["id"],
            actor_email=norm_email,
            actor_role="student",
            target=student["reg_no"],
            status="success",
            details="Student verified college email and set password.",
        )
        return True, "College email verified and password configured. You may now log in."

    # ------------------------------------------------------------------
    # Staff provisioning & permission management
    # ------------------------------------------------------------------
    def create_staff_account(
        self,
        *,
        email: str,
        full_name: str,
        password: Optional[str] = None,
        permissions: Optional[dict[str, bool]] = None,
        allowed_departments: Optional[list[str]] = None,
        use_invite: bool = False,
        created_by: Optional[int] = None,
        actor_email: Optional[str] = None,
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        if not is_valid_email(norm_email):
            raise ValueError("Invalid staff email address.")
        if self.get_user_by_email(norm_email):
            raise ValueError("An account with this email already exists.")

        perms = dict(config.STAFF_PERMISSION_DEFAULTS)
        if permissions:
            for k in perms:
                if k in permissions:
                    perms[k] = bool(permissions[k])

        invite_code: Optional[str] = None
        expires_at: Optional[str] = None
        pw_hash: Optional[str] = None
        email_verified = 0
        must_change = 1

        if use_invite or not password:
            invite_code = generate_invite_code()
            expires_at = utc_future_iso(hours=config.INVITE_TTL_HOURS)
        else:
            ok, msg = validate_password_strength(password, email=norm_email)
            if not ok:
                raise ValueError(msg)
            pw_hash = hash_password(password)
            email_verified = 1
            must_change = 0

        now = utc_now_iso()
        with self.db.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (
                    email, full_name, role, password_hash, student_id,
                    is_active, email_verified, must_change_password,
                    failed_attempts, created_at, updated_at
                ) VALUES (?, ?, 'staff', ?, NULL, 1, ?, ?, 0, ?, ?)
                """,
                (
                    norm_email,
                    full_name.strip() or norm_email.split("@")[0],
                    pw_hash,
                    email_verified,
                    must_change,
                    now,
                    now,
                ),
            )
            staff_id = int(cursor.lastrowid)

            conn.execute(
                """
                INSERT INTO staff_permissions (
                    user_id, can_view_records, can_search_students, can_view_stats,
                    can_view_emails, can_export_reports, can_use_voice,
                    allowed_departments, updated_at, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    staff_id,
                    1 if perms["can_view_records"] else 0,
                    1 if perms["can_search_students"] else 0,
                    1 if perms["can_view_stats"] else 0,
                    1 if perms["can_view_emails"] else 0,
                    1 if perms["can_export_reports"] else 0,
                    1 if perms["can_use_voice"] else 0,
                    json.dumps(allowed_departments or [], ensure_ascii=False),
                    now,
                    created_by,
                ),
            )

            if invite_code and expires_at:
                conn.execute(
                    """
                    INSERT INTO verification_tokens (
                        user_id, email, purpose, token_hash, expires_at, created_by, created_at
                    ) VALUES (?, ?, 'staff_invite', ?, ?, ?, ?)
                    """,
                    (staff_id, norm_email, hash_token(invite_code), expires_at, created_by, now),
                )

        self.db.log_event(
            action="STAFF_CREATED",
            user_id=created_by,
            actor_email=actor_email,
            actor_role="admin",
            target=norm_email,
            status="success",
            details=f"Created staff account; invite_mode={bool(invite_code)}",
        )
        return {
            "user": self.get_user_by_id(staff_id),
            "permissions": self.get_staff_permissions(staff_id),
            "invite_code": invite_code,
            "expires_at": expires_at,
        }

    def activate_staff_invite(
        self,
        *,
        email: str,
        invite_code: str,
        new_password: str,
    ) -> tuple[bool, str]:
        norm_email = normalize_email(email)
        user = self.get_user_by_email(norm_email)
        if not user or user["role"] != "staff" or not user["is_active"]:
            return False, "Invalid staff email or invitation code."
        ok, msg = validate_password_strength(new_password, email=norm_email)
        if not ok:
            return False, msg

        now = utc_now()
        now_iso = now.isoformat()
        with self.db.get_connection() as conn:
            tok = conn.execute(
                """
                SELECT * FROM verification_tokens
                WHERE email = ? AND purpose = 'staff_invite' AND used_at IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (norm_email,),
            ).fetchone()
            if not tok:
                return False, "Invalid or expired invitation code."
            exp = parse_iso_datetime(tok["expires_at"])
            if exp is None or exp < now or tok["attempts"] >= 5 or not verify_token_hash(invite_code, tok["token_hash"]):
                conn.execute(
                    "UPDATE verification_tokens SET attempts = attempts + 1 WHERE id = ?",
                    (tok["id"],),
                )
                return False, "Invalid or expired invitation code."

            conn.execute("UPDATE verification_tokens SET used_at = ? WHERE id = ?", (now_iso, tok["id"]))
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, email_verified = 1, must_change_password = 0, updated_at = ?
                WHERE id = ?
                """,
                (hash_password(new_password), now_iso, user["id"]),
            )
        self.db.log_event(
            action="STAFF_ACTIVATED",
            user_id=user["id"],
            actor_email=norm_email,
            actor_role="staff",
            target=norm_email,
            status="success",
            details="Staff account activated via invitation code.",
        )
        return True, "Staff account activated. You may now log in."

    def get_staff_permissions(self, user_id: int) -> dict[str, Any]:
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM staff_permissions WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
            if not row:
                return {**config.STAFF_PERMISSION_DEFAULTS, "allowed_departments": []}
            depts: list[str] = []
            try:
                depts = json.loads(row["allowed_departments"] or "[]")
            except json.JSONDecodeError:
                depts = []
            return {
                "can_view_records": bool(row["can_view_records"]),
                "can_search_students": bool(row["can_search_students"]),
                "can_view_stats": bool(row["can_view_stats"]),
                "can_view_emails": bool(row["can_view_emails"]),
                "can_export_reports": bool(row["can_export_reports"]),
                "can_use_voice": bool(row["can_use_voice"]),
                "allowed_departments": depts,
            }

    def update_staff_permissions(
        self,
        *,
        staff_user_id: int,
        permissions: dict[str, bool],
        allowed_departments: Optional[list[str]] = None,
        admin_user_id: Optional[int] = None,
        actor_email: Optional[str] = None,
    ) -> dict[str, Any]:
        target = self.get_user_by_id(staff_user_id)
        if not target or target["role"] != "staff":
            raise ValueError("Target user is not a staff account.")
        now = utc_now_iso()
        merged = dict(config.STAFF_PERMISSION_DEFAULTS)
        current = self.get_staff_permissions(staff_user_id)
        for k in merged:
            merged[k] = bool(permissions.get(k, current.get(k, True)))
        depts = allowed_departments if allowed_departments is not None else current.get("allowed_departments", [])

        with self.db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO staff_permissions (
                    user_id, can_view_records, can_search_students, can_view_stats,
                    can_view_emails, can_export_reports, can_use_voice,
                    allowed_departments, updated_at, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    can_view_records = excluded.can_view_records,
                    can_search_students = excluded.can_search_students,
                    can_view_stats = excluded.can_view_stats,
                    can_view_emails = excluded.can_view_emails,
                    can_export_reports = excluded.can_export_reports,
                    can_use_voice = excluded.can_use_voice,
                    allowed_departments = excluded.allowed_departments,
                    updated_at = excluded.updated_at,
                    updated_by = excluded.updated_by
                """,
                (
                    int(staff_user_id),
                    1 if merged["can_view_records"] else 0,
                    1 if merged["can_search_students"] else 0,
                    1 if merged["can_view_stats"] else 0,
                    1 if merged["can_view_emails"] else 0,
                    1 if merged["can_export_reports"] else 0,
                    1 if merged["can_use_voice"] else 0,
                    json.dumps(depts, ensure_ascii=False),
                    now,
                    admin_user_id,
                ),
            )

        self.db.log_event(
            action="STAFF_PERMISSIONS_UPDATED",
            user_id=admin_user_id,
            actor_email=actor_email,
            actor_role="admin",
            target=target["email"],
            status="success",
            details=f"Permissions updated: {json.dumps(merged)}",
        )
        return self.get_staff_permissions(staff_user_id)

    # ------------------------------------------------------------------
    # Account status & password reset
    # ------------------------------------------------------------------
    def set_user_active_status(
        self,
        *,
        target_user_id: int,
        is_active: bool,
        admin_user_id: Optional[int] = None,
        actor_email: Optional[str] = None,
    ) -> dict[str, Any]:
        target = self.get_user_by_id(target_user_id)
        if not target:
            raise ValueError("User not found.")
        if target["role"] == "admin" and not is_active and admin_user_id == target_user_id:
            raise ValueError("Administrators cannot deactivate their own active account.")

        now = utc_now_iso()
        with self.db.get_connection() as conn:
            conn.execute(
                "UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?",
                (1 if is_active else 0, now, int(target_user_id)),
            )
            if not is_active:
                conn.execute(
                    """
                    UPDATE sessions
                    SET is_active = 0, revoked_at = ?
                    WHERE user_id = ? AND is_active = 1
                    """,
                    (now, int(target_user_id)),
                )

        self.db.log_event(
            action="ACCOUNT_STATUS_CHANGED",
            user_id=admin_user_id,
            actor_email=actor_email,
            actor_role="admin",
            target=target["email"],
            status="success",
            details=f"is_active set to {bool(is_active)}",
        )
        return self.get_user_by_id(target_user_id)  # type: ignore[return-value]

    def initiate_password_reset(
        self,
        *,
        email: str,
        admin_user_id: Optional[int] = None,
        actor_email: Optional[str] = None,
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        user = self.get_user_by_email(norm_email)
        if not user or not user["is_active"]:
            raise ValueError("No active account found for that email address.")

        otp = generate_otp(6)
        expires_at = utc_future_iso(minutes=config.OTP_TTL_MINUTES)
        now = utc_now_iso()

        with self.db.get_connection() as conn:
            conn.execute(
                """
                UPDATE verification_tokens
                SET used_at = ?
                WHERE email = ? AND purpose = 'password_reset' AND used_at IS NULL
                """,
                (now, norm_email),
            )
            conn.execute(
                """
                INSERT INTO verification_tokens (
                    user_id, email, purpose, token_hash, expires_at, created_by, created_at
                ) VALUES (?, ?, 'password_reset', ?, ?, ?, ?)
                """,
                (user["id"], norm_email, hash_token(otp), expires_at, admin_user_id, now),
            )

        email_sent = _send_email_if_configured(
            norm_email,
            "ULTRON Password Reset OTP",
            f"Your ULTRON password reset OTP is: {otp}\nThis code expires at (UTC): {expires_at}",
        )

        self.db.log_event(
            action="PASSWORD_RESET_ISSUED",
            user_id=admin_user_id or user["id"],
            actor_email=actor_email or norm_email,
            actor_role="admin" if admin_user_id else user["role"],
            target=norm_email,
            status="success",
            details=f"Password reset OTP issued; smtp_sent={email_sent}",
        )
        return {
            "email": norm_email,
            "otp": otp,
            "expires_at": expires_at,
            "email_sent": email_sent,
        }

    def complete_password_reset(
        self,
        *,
        email: str,
        otp_code: str,
        new_password: str,
    ) -> tuple[bool, str]:
        norm_email = normalize_email(email)
        user = self.get_user_by_email(norm_email)
        if not user or not user["is_active"]:
            return False, "Invalid email or reset code."

        reg_no = ""
        if user.get("student_id"):
            student = self.db.get_student_by_id(int(user["student_id"]))
            if student:
                reg_no = student["reg_no"]

        ok, msg = validate_password_strength(new_password, email=norm_email, reg_no=reg_no)
        if not ok:
            return False, msg

        now = utc_now()
        now_iso = now.isoformat()
        with self.db.get_connection() as conn:
            tok = conn.execute(
                """
                SELECT * FROM verification_tokens
                WHERE email = ? AND purpose = 'password_reset' AND used_at IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (norm_email,),
            ).fetchone()
            if not tok:
                return False, "Invalid or expired reset code."
            exp = parse_iso_datetime(tok["expires_at"])
            if exp is None or exp < now or tok["attempts"] >= 5 or not verify_token_hash(otp_code, tok["token_hash"]):
                conn.execute(
                    "UPDATE verification_tokens SET attempts = attempts + 1 WHERE id = ?",
                    (tok["id"],),
                )
                return False, "Invalid or expired reset code."

            conn.execute("UPDATE verification_tokens SET used_at = ? WHERE id = ?", (now_iso, tok["id"]))
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, email_verified = 1, must_change_password = 0,
                    failed_attempts = 0, locked_until = NULL, updated_at = ?
                WHERE id = ?
                """,
                (hash_password(new_password), now_iso, user["id"]),
            )
            conn.execute(
                """
                UPDATE sessions
                SET is_active = 0, revoked_at = ?
                WHERE user_id = ? AND is_active = 1
                """,
                (now_iso, user["id"]),
            )

        self.db.log_event(
            action="PASSWORD_RESET_COMPLETED",
            user_id=user["id"],
            actor_email=norm_email,
            actor_role=user["role"],
            target=norm_email,
            status="success",
            details="Password updated via OTP reset and prior sessions revoked.",
        )
        return True, "Password reset successfully. Please log in with your new password."

    def change_password(
        self,
        *,
        user_id: int,
        current_password: str,
        new_password: str,
    ) -> tuple[bool, str]:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if not row:
                return False, "Account not found."
            if not verify_password(current_password, row["password_hash"]):
                return False, "Current password is incorrect."
            reg_no = ""
            if row["student_id"]:
                student = self.db.get_student_by_id(int(row["student_id"]))
                if student:
                    reg_no = student["reg_no"]
            ok, msg = validate_password_strength(new_password, email=row["email"], reg_no=reg_no)
            if not ok:
                return False, msg
            now_iso = utc_now_iso()
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, must_change_password = 0, updated_at = ?
                WHERE id = ?
                """,
                (hash_password(new_password), now_iso, int(user_id)),
            )
        self.db.log_event(
            action="PASSWORD_CHANGED",
            user_id=int(user_id),
            actor_email=row["email"],
            actor_role=row["role"],
            target=row["email"],
            status="success",
            details="User updated password.",
        )
        return True, "Password updated successfully."

    # ------------------------------------------------------------------
    # Login, Session Validation & Logout
    # ------------------------------------------------------------------
    def login(self, email: str, password: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
        """Authenticate a user by email and password, creating a server-side session."""
        norm_email = normalize_email(email)
        if not norm_email or not password:
            return False, "Email and password are required.", None

        with self.db.get_connection() as conn:
            user_row = conn.execute(
                "SELECT * FROM users WHERE email = ?",
                (norm_email,),
            ).fetchone()

            if not user_row:
                self.db.log_event(
                    action="LOGIN_FAILED",
                    actor_email=norm_email,
                    status="denied",
                    details="Unknown email.",
                    conn=conn,
                )
                return False, "Invalid email or password.", None

            if not user_row["is_active"]:
                self.db.log_event(
                    action="LOGIN_FAILED",
                    user_id=user_row["id"],
                    actor_email=norm_email,
                    actor_role=user_row["role"],
                    status="denied",
                    details="Account inactive.",
                    conn=conn,
                )
                return False, "Your account is deactivated. Please contact the administrator.", None

            now = utc_now()
            locked_until = parse_iso_datetime(user_row["locked_until"])
            if locked_until and locked_until > now:
                return (
                    False,
                    f"Account temporarily locked after repeated failures. Try again after {locked_until.strftime('%H:%M UTC')}.",
                    None,
                )

            if not user_row["email_verified"] or not user_row["password_hash"]:
                self.db.log_event(
                    action="LOGIN_FAILED",
                    user_id=user_row["id"],
                    actor_email=norm_email,
                    actor_role=user_row["role"],
                    status="denied",
                    details="Email not verified or password not yet activated.",
                    conn=conn,
                )
                return (
                    False,
                    "Account email is not verified yet. Please complete account activation first.",
                    None,
                )

            if not verify_password(password, user_row["password_hash"]):
                attempts = int(user_row["failed_attempts"] or 0) + 1
                lock_iso = (
                    utc_future_iso(minutes=config.LOCKOUT_MINUTES)
                    if attempts >= config.MAX_LOGIN_ATTEMPTS
                    else None
                )
                conn.execute(
                    """
                    UPDATE users
                    SET failed_attempts = ?, locked_until = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (attempts, lock_iso, now.isoformat(), user_row["id"]),
                )
                self.db.log_event(
                    action="LOGIN_FAILED",
                    user_id=user_row["id"],
                    actor_email=norm_email,
                    actor_role=user_row["role"],
                    status="denied",
                    details=f"Invalid password (attempt {attempts}).",
                    conn=conn,
                )
                return False, "Invalid email or password.", None

            # Upgrade password hash if legacy bcrypt or outdated Argon2 parameters
            new_hash = hash_password(password) if needs_rehash(user_row["password_hash"]) else user_row["password_hash"]
            now_iso = now.isoformat()
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, failed_attempts = 0, locked_until = NULL,
                    last_login_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_hash, now_iso, now_iso, user_row["id"]),
            )

            raw_session_token = generate_session_token()
            expires_at = utc_future_iso(minutes=config.SESSION_TTL_MINUTES)
            conn.execute(
                """
                INSERT INTO sessions (
                    session_token_hash, user_id, role, is_active, created_at, expires_at, last_seen_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    hash_token(raw_session_token),
                    user_row["id"],
                    user_row["role"],
                    now_iso,
                    expires_at,
                    now_iso,
                ),
            )

        self.db.log_event(
            action="LOGIN_SUCCESS",
            user_id=user_row["id"],
            actor_email=norm_email,
            actor_role=user_row["role"],
            status="success",
            details="Authenticated via Argon2/session token.",
        )

        context = self.validate_session(raw_session_token)
        return True, "Authentication successful.", context

    def validate_session(self, session_token: Optional[str]) -> Optional[dict[str, Any]]:
        """Verify an active session token and hydrate current user, profile, and permissions."""
        if not session_token:
            return None
        token_hash = hash_token(session_token)
        now = utc_now()
        with self.db.get_connection() as conn:
            row = conn.execute(
                """
                SELECT s.id AS session_id, s.expires_at, s.is_active AS session_active,
                       u.id, u.email, u.full_name, u.role, u.student_id,
                       u.is_active AS user_active, u.email_verified, u.must_change_password,
                       u.last_login_at
                FROM sessions s
                JOIN users u ON s.user_id = u.id
                WHERE s.session_token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row or not row["session_active"] or not row["user_active"]:
                return None
            exp = parse_iso_datetime(row["expires_at"])
            if exp is None or exp < now:
                conn.execute(
                    "UPDATE sessions SET is_active = 0, revoked_at = ? WHERE id = ?",
                    (now.isoformat(), row["session_id"]),
                )
                return None
            conn.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
                (now.isoformat(), row["session_id"]),
            )

        user_dict = {
            "id": row["id"],
            "email": row["email"],
            "full_name": row["full_name"],
            "role": row["role"],
            "student_id": row["student_id"],
            "is_active": bool(row["user_active"]),
            "email_verified": bool(row["email_verified"]),
            "must_change_password": bool(row["must_change_password"]),
            "last_login_at": row["last_login_at"],
        }
        student_profile = (
            self.db.get_student_by_id(int(row["student_id"]))
            if row["role"] == "student" and row["student_id"]
            else None
        )
        staff_permissions = (
            self.get_staff_permissions(int(row["id"])) if row["role"] == "staff" else None
        )
        return {
            "session_token": session_token,
            "session_expires_at": row["expires_at"],
            "user": user_dict,
            "student_profile": student_profile,
            "staff_permissions": staff_permissions,
        }

    def logout(self, session_token: Optional[str]) -> None:
        """Revoke an active session token."""
        if not session_token:
            return
        token_hash = hash_token(session_token)
        now_iso = utc_now_iso()
        with self.db.get_connection() as conn:
            row = conn.execute(
                """
                SELECT s.user_id, u.email, u.role
                FROM sessions s
                JOIN users u ON s.user_id = u.id
                WHERE s.session_token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            conn.execute(
                """
                UPDATE sessions
                SET is_active = 0, revoked_at = ?
                WHERE session_token_hash = ?
                """,
                (now_iso, token_hash),
            )
        if row:
            self.db.log_event(
                action="LOGOUT",
                user_id=row["user_id"],
                actor_email=row["email"],
                actor_role=row["role"],
                status="success",
                details="Session terminated.",
            )

    def get_public_context(
        self,
        *,
        role: str = "staff",
        student_id: Optional[int] = None,
    ) -> dict[str, Any]:
        """Return a direct-entry public workspace context without requiring login credentials."""
        chosen_role = role if role in {"student", "staff", "admin"} else "staff"
        now_iso = utc_now_iso()

        if chosen_role == "student":
            students = self.db.list_students(include_inactive=False)
            selected_student = None
            if student_id is not None:
                selected_student = next((s for s in students if int(s["id"]) == int(student_id)), None)
            if selected_student is None and students:
                selected_student = students[0]

            if not selected_student:
                # Fallback to public staff view if no student records exist yet
                chosen_role = "staff"
            else:
                stu_email = normalize_email(selected_student["college_email"])
                with self.db.get_connection() as conn:
                    row = conn.execute(
                        "SELECT * FROM users WHERE student_id = ? OR email = ?",
                        (int(selected_student["id"]), stu_email),
                    ).fetchone()
                    if not row:
                        cursor = conn.execute(
                            """
                            INSERT INTO users (
                                email, full_name, role, password_hash, student_id,
                                is_active, email_verified, must_change_password,
                                failed_attempts, created_at, updated_at
                            ) VALUES (?, ?, 'student', NULL, ?, 1, 1, 0, 0, ?, ?)
                            """,
                            (stu_email, selected_student["name"], int(selected_student["id"]), now_iso, now_iso),
                        )
                        user_id = int(cursor.lastrowid)
                        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

                return {
                    "session_token": None,
                    "public_mode": True,
                    "user": {
                        "id": row["id"],
                        "email": row["email"],
                        "full_name": row["full_name"],
                        "role": "student",
                        "student_id": int(selected_student["id"]),
                        "is_active": True,
                        "email_verified": True,
                        "must_change_password": False,
                        "last_login_at": now_iso,
                    },
                    "student_profile": selected_student,
                    "staff_permissions": None,
                }

        if chosen_role == "admin":
            with self.db.get_connection() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE role = 'admin' AND is_active = 1 ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if not row:
                    cursor = conn.execute(
                        """
                        INSERT INTO users (
                            email, full_name, role, password_hash, student_id,
                            is_active, email_verified, must_change_password,
                            failed_attempts, created_at, updated_at
                        ) VALUES ('admin@cietcbe.edu.in', 'Administrator', 'admin', NULL, NULL, 1, 1, 0, 0, ?, ?)
                        """,
                        (now_iso, now_iso),
                    )
                    row = conn.execute("SELECT * FROM users WHERE id = ?", (int(cursor.lastrowid),)).fetchone()
            return {
                "session_token": None,
                "public_mode": True,
                "user": {
                    "id": row["id"],
                    "email": row["email"],
                    "full_name": row["full_name"],
                    "role": "admin",
                    "student_id": None,
                    "is_active": True,
                    "email_verified": True,
                    "must_change_password": False,
                    "last_login_at": now_iso,
                },
                "student_profile": None,
                "staff_permissions": None,
            }

        # Default: staff public assistant workspace
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE role = 'staff' AND is_active = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if not row:
                cursor = conn.execute(
                    """
                    INSERT INTO users (
                        email, full_name, role, password_hash, student_id,
                        is_active, email_verified, must_change_password,
                        failed_attempts, created_at, updated_at
                    ) VALUES ('staff@cietcbe.edu.in', 'College Staff', 'staff', NULL, NULL, 1, 1, 0, 0, ?, ?)
                    """,
                    (now_iso, now_iso),
                )
                staff_id = int(cursor.lastrowid)
                perms = config.STAFF_PERMISSION_DEFAULTS
                conn.execute(
                    """
                    INSERT INTO staff_permissions (
                        user_id, can_view_records, can_search_students, can_view_stats,
                        can_view_emails, can_export_reports, can_use_voice,
                        allowed_departments, updated_at, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, NULL)
                    """,
                    (
                        staff_id,
                        1 if perms["can_view_records"] else 0,
                        1 if perms["can_search_students"] else 0,
                        1 if perms["can_view_stats"] else 0,
                        1 if perms["can_view_emails"] else 0,
                        1 if perms["can_export_reports"] else 0,
                        1 if perms["can_use_voice"] else 0,
                        now_iso,
                    ),
                )
                row = conn.execute("SELECT * FROM users WHERE id = ?", (staff_id,)).fetchone()

        return {
            "session_token": None,
            "public_mode": True,
            "user": {
                "id": row["id"],
                "email": row["email"],
                "full_name": row["full_name"],
                "role": "staff",
                "student_id": None,
                "is_active": True,
                "email_verified": True,
                "must_change_password": False,
                "last_login_at": now_iso,
            },
            "student_profile": None,
            "staff_permissions": self.get_staff_permissions(int(row["id"])),
        }
