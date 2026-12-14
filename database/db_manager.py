"""Database manager for SQLite operations in ULTRON."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import config
from database.schema import init_schema
from modules.security import normalize_email, utc_now_iso

ALLOWED_STUDENT_UPDATE_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "college_email",
        "start_date",
        "end_date",
        "department",
        "college",
        "course_name",
        "extra_attributes",
        "is_active",
    }
)


def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    data = dict(row)
    if "extra_attributes" in data and isinstance(data["extra_attributes"], str):
        try:
            data["extra_attributes"] = json.loads(data["extra_attributes"] or "{}")
        except json.JSONDecodeError:
            data["extra_attributes"] = {}
    return data


class DatabaseManager:
    """Manages SQLite connections, schema lifecycle, student data, imports, and logs."""

    def __init__(self, db_path: Path | str = config.DB_PATH) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if str(self.db_path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create schema tables and seed default application settings."""
        with self.get_connection() as conn:
            init_schema(conn)
            now = utc_now_iso()
            defaults = {
                "dataset_complete_confirmed": "false",
                "active_course_name": config.DEFAULT_COURSE_NAME,
            }
            for key, value in defaults.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO app_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (key, value, now),
                )

    # ------------------------------------------------------------------
    # Application settings
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, str(value), now),
            )

    def is_dataset_complete_confirmed(self) -> bool:
        return (self.get_setting("dataset_complete_confirmed", "false") or "false").lower() == "true"

    # ------------------------------------------------------------------
    # Audit logs
    # ------------------------------------------------------------------
    def log_event(
        self,
        *,
        action: str,
        user_id: Optional[int] = None,
        actor_email: Optional[str] = None,
        actor_role: Optional[str] = None,
        target: Optional[str] = None,
        status: str = "success",
        details: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> None:
        params = (
            user_id,
            actor_email,
            actor_role,
            action,
            target,
            status,
            details,
            utc_now_iso(),
        )
        sql = """
            INSERT INTO audit_logs (
                user_id, actor_email, actor_role, action, target, status, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        if conn is not None:
            conn.execute(sql, params)
            return
        with self.get_connection() as new_conn:
            new_conn.execute(sql, params)

    def get_audit_logs(
        self,
        *,
        limit: int = 200,
        action_filter: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM audit_logs WHERE 1=1"
        params: list[Any] = []
        if action_filter:
            query += " AND action = ?"
            params.append(action_filter)
        if status_filter:
            query += " AND status = ?"
            params.append(status_filter)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Student queries & CRUD
    # ------------------------------------------------------------------
    def get_student_by_id(self, student_id: int) -> Optional[dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM students WHERE id = ?",
                (int(student_id),),
            ).fetchone()
            return _row_to_dict(row)

    def get_student_by_reg_no(self, reg_no: str) -> Optional[dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM students WHERE UPPER(TRIM(reg_no)) = UPPER(TRIM(?))",
                (str(reg_no),),
            ).fetchone()
            return _row_to_dict(row)

    def find_students_by_reg_suffix(
        self,
        suffix: str,
        *,
        allowed_departments: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        cleaned = str(suffix or "").strip()
        if not cleaned:
            return []
        escaped = cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = "SELECT * FROM students WHERE is_active = 1 AND UPPER(TRIM(reg_no)) LIKE UPPER(?) ESCAPE '\\'"
        params: list[Any] = [f"%{escaped}"]
        if allowed_departments:
            placeholders = ",".join("?" for _ in allowed_departments)
            query += f" AND LOWER(TRIM(department)) IN ({placeholders})"
            params.extend(d.strip().lower() for d in allowed_departments)
        query += " ORDER BY reg_no ASC"
        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [_row_to_dict(r) for r in rows if r is not None]

    def get_student_by_email(self, email: str) -> Optional[dict[str, Any]]:
        norm = normalize_email(email)
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM students WHERE LOWER(TRIM(college_email)) = ?",
                (norm,),
            ).fetchone()
            return _row_to_dict(row)

    def list_students(
        self,
        *,
        include_inactive: bool = False,
        department: Optional[str] = None,
        allowed_departments: Optional[list[str]] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM students WHERE 1=1"
        params: list[Any] = []
        if not include_inactive:
            query += " AND is_active = 1"
        if department:
            query += " AND LOWER(TRIM(department)) = LOWER(TRIM(?))"
            params.append(department)
        if allowed_departments:
            placeholders = ",".join("?" for _ in allowed_departments)
            query += f" AND LOWER(TRIM(department)) IN ({placeholders})"
            params.extend(d.strip().lower() for d in allowed_departments)
        if search:
            term = f"%{search.strip()}%"
            query += " AND (name LIKE ? OR reg_no LIKE ? OR college_email LIKE ?)"
            params.extend([term, term, term])
        query += " ORDER BY reg_no ASC, name ASC"
        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [_row_to_dict(r) for r in rows if r is not None]

    def update_student_record(
        self,
        student_id: int,
        updates: dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        actor_email: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        filtered: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in ALLOWED_STUDENT_UPDATE_FIELDS:
                raise ValueError(f"Unsupported student field: {key}")
            if key == "college_email":
                filtered[key] = normalize_email(str(value))
            elif key == "extra_attributes" and isinstance(value, dict):
                filtered[key] = json.dumps(value, ensure_ascii=False)
            elif key == "is_active":
                filtered[key] = 1 if bool(value) else 0
            else:
                filtered[key] = str(value).strip() if value is not None else ""

        if not filtered:
            return self.get_student_by_id(student_id)

        filtered["updated_at"] = utc_now_iso()
        set_clause = ", ".join(f"{col} = ?" for col in filtered.keys())
        values = list(filtered.values()) + [int(student_id)]

        with self.get_connection() as conn:
            existing = conn.execute(
                "SELECT * FROM students WHERE id = ?",
                (int(student_id),),
            ).fetchone()
            if not existing:
                return None

            conn.execute(
                f"UPDATE students SET {set_clause} WHERE id = ?",
                values,
            )

            # Keep linked student user full_name/email synced if updated
            if "name" in filtered or "college_email" in filtered:
                new_name = filtered.get("name", existing["name"])
                new_email = filtered.get("college_email", existing["college_email"])
                conn.execute(
                    """
                    UPDATE users
                    SET full_name = ?, email = ?, updated_at = ?
                    WHERE student_id = ? AND role = 'student'
                    """,
                    (new_name, new_email, filtered["updated_at"], int(student_id)),
                )

            updated = conn.execute(
                "SELECT * FROM students WHERE id = ?",
                (int(student_id),),
            ).fetchone()

        self.log_event(
            action="RECORD_UPDATED",
            user_id=actor_user_id,
            actor_email=actor_email,
            actor_role=actor_role,
            target=f"student_id={student_id}",
            status="success",
            details=f"Updated fields: {', '.join(sorted(k for k in filtered if k != 'updated_at'))}",
        )
        return _row_to_dict(updated)

    # ------------------------------------------------------------------
    # Excel Import Persistence & Snapshots
    # ------------------------------------------------------------------
    def commit_import_records(
        self,
        *,
        records: list[dict[str, Any]],
        filename: str,
        sheet_name: str,
        backup_path: Optional[str],
        course_name: str,
        column_mapping: dict[str, str],
        extra_columns: list[str],
        duplicate_count: int,
        missing_value_count: int,
        validation_errors: list[str],
        is_complete_college_dataset: bool,
        imported_by: Optional[int],
        actor_email: Optional[str] = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Atomically snapshot existing records, insert new records, and update changed records."""
        now = utc_now_iso()
        with self.get_connection() as conn:
            existing_rows = conn.execute("SELECT * FROM students").fetchall()
            existing_by_reg: dict[str, dict[str, Any]] = {}
            snapshot_list: list[dict[str, Any]] = []
            for row in existing_rows:
                row_dict = _row_to_dict(row)
                if row_dict:
                    snapshot_list.append(row_dict)
                    existing_by_reg[row_dict["reg_no"].strip().upper()] = row_dict

            # Insert import_history header first to obtain import_id
            cursor = conn.execute(
                """
                INSERT INTO import_history (
                    filename, sheet_name, backup_path, course_name,
                    column_mapping, extra_columns, total_rows,
                    new_count, updated_count, unchanged_count,
                    duplicate_count, missing_value_count, validation_errors,
                    is_complete_college_dataset, imported_by, imported_at, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    filename,
                    sheet_name,
                    backup_path,
                    course_name,
                    json.dumps(column_mapping, ensure_ascii=False),
                    json.dumps(extra_columns, ensure_ascii=False),
                    len(records),
                    int(duplicate_count),
                    int(missing_value_count),
                    json.dumps(validation_errors, ensure_ascii=False),
                    1 if is_complete_college_dataset else 0,
                    imported_by,
                    now,
                    notes,
                ),
            )
            import_id = int(cursor.lastrowid)

            if snapshot_list:
                conn.execute(
                    """
                    INSERT INTO student_snapshots (import_id, snapshot_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (import_id, json.dumps(snapshot_list, ensure_ascii=False), now),
                )

            new_count = 0
            updated_count = 0
            unchanged_count = 0

            compare_fields = (
                "name",
                "college_email",
                "start_date",
                "end_date",
                "department",
                "college",
                "course_name",
                "extra_attributes",
            )

            for rec in records:
                reg_key = rec["reg_no"].strip().upper()
                extra_json = json.dumps(rec.get("extra_attributes") or {}, ensure_ascii=False)
                if reg_key not in existing_by_reg:
                    conn.execute(
                        """
                        INSERT INTO students (
                            name, reg_no, college_email, start_date, end_date,
                            department, college, course_name, extra_attributes,
                            is_active, last_import_id, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            rec["name"],
                            rec["reg_no"],
                            normalize_email(rec["college_email"]),
                            rec["start_date"],
                            rec["end_date"],
                            rec["department"],
                            rec["college"],
                            rec.get("course_name") or course_name,
                            extra_json,
                            import_id,
                            now,
                            now,
                        ),
                    )
                    new_count += 1
                else:
                    old = existing_by_reg[reg_key]
                    candidate_vals = {
                        "name": rec["name"],
                        "college_email": normalize_email(rec["college_email"]),
                        "start_date": rec["start_date"],
                        "end_date": rec["end_date"],
                        "department": rec["department"],
                        "college": rec["college"],
                        "course_name": rec.get("course_name") or course_name,
                        "extra_attributes": rec.get("extra_attributes") or {},
                    }
                    changed = any(old.get(f) != candidate_vals[f] for f in compare_fields)
                    if changed:
                        conn.execute(
                            """
                            UPDATE students
                            SET name = ?, college_email = ?, start_date = ?, end_date = ?,
                                department = ?, college = ?, course_name = ?,
                                extra_attributes = ?, last_import_id = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                candidate_vals["name"],
                                candidate_vals["college_email"],
                                candidate_vals["start_date"],
                                candidate_vals["end_date"],
                                candidate_vals["department"],
                                candidate_vals["college"],
                                candidate_vals["course_name"],
                                extra_json,
                                import_id,
                                now,
                                int(old["id"]),
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE users
                            SET full_name = ?, email = ?, updated_at = ?
                            WHERE student_id = ? AND role = 'student'
                            """,
                            (
                                candidate_vals["name"],
                                candidate_vals["college_email"],
                                now,
                                int(old["id"]),
                            ),
                        )
                        updated_count += 1
                    else:
                        unchanged_count += 1

            conn.execute(
                """
                UPDATE import_history
                SET new_count = ?, updated_count = ?, unchanged_count = ?
                WHERE id = ?
                """,
                (new_count, updated_count, unchanged_count, import_id),
            )

            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES ('dataset_complete_confirmed', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                ("true" if is_complete_college_dataset else "false", now),
            )
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES ('active_course_name', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (course_name, now),
            )

        self.log_event(
            action="EXCEL_IMPORT",
            user_id=imported_by,
            actor_email=actor_email,
            actor_role="admin",
            target=filename,
            status="success",
            details=(
                f"Import #{import_id}: total={len(records)}, new={new_count}, "
                f"updated={updated_count}, unchanged={unchanged_count}, course={course_name}"
            ),
        )
        return {
            "import_id": import_id,
            "filename": filename,
            "sheet_name": sheet_name,
            "total_rows": len(records),
            "new_count": new_count,
            "updated_count": updated_count,
            "unchanged_count": unchanged_count,
            "duplicate_count": duplicate_count,
            "missing_value_count": missing_value_count,
            "course_name": course_name,
            "backup_path": backup_path,
            "imported_at": now,
        }

    def get_import_history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT ih.*, u.email AS imported_by_email
                FROM import_history ih
                LEFT JOIN users u ON ih.imported_by = u.id
                ORDER BY ih.id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
            results = []
            for row in rows:
                d = dict(row)
                for json_col, default in (
                    ("column_mapping", {}),
                    ("extra_columns", []),
                    ("validation_errors", []),
                ):
                    try:
                        d[json_col] = json.loads(d.get(json_col) or json.dumps(default))
                    except json.JSONDecodeError:
                        d[json_col] = default
                results.append(d)
            return results

    def get_latest_import(self) -> Optional[dict[str, Any]]:
        items = self.get_import_history(limit=1)
        return items[0] if items else None

    # ------------------------------------------------------------------
    # Conversation history
    # ------------------------------------------------------------------
    def save_message(
        self,
        *,
        user_id: int,
        session_id: str,
        role: str,
        content: str,
        intent: Optional[str] = None,
        input_mode: str = "text",
        interaction_id: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> int:
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO conversation_messages (
                    user_id, session_id, role, content, intent,
                    input_mode, interaction_id, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    str(session_id),
                    role,
                    content,
                    intent,
                    input_mode,
                    interaction_id,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    utc_now_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def get_conversation_history(
        self,
        *,
        user_id: int,
        session_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM conversation_messages WHERE user_id = ?"
        params: list[Any] = [int(user_id)]
        if session_id:
            query += " AND session_id = ?"
            params.append(session_id)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            messages = []
            for r in reversed(rows):
                item = dict(r)
                try:
                    item["metadata"] = json.loads(item.get("metadata_json") or "{}")
                except json.JSONDecodeError:
                    item["metadata"] = {}
                messages.append(item)
            return messages

    def clear_conversation_history(
        self,
        *,
        user_id: int,
        session_id: Optional[str] = None,
    ) -> None:
        with self.get_connection() as conn:
            if session_id:
                conn.execute(
                    "DELETE FROM conversation_messages WHERE user_id = ? AND session_id = ?",
                    (int(user_id), session_id),
                )
            else:
                conn.execute(
                    "DELETE FROM conversation_messages WHERE user_id = ?",
                    (int(user_id),),
                )
