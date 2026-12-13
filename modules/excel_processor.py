"""Excel workbook detection, column mapping, validation, backup, and diff preview processor."""

from __future__ import annotations

import io
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any, BinaryIO, Optional

import openpyxl
import pandas as pd

import config
from database.db_manager import DatabaseManager
from modules.security import is_valid_email, is_valid_reg_no, normalize_email, utc_now


def _normalize_header(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(name or "").strip().lower()).strip()


def _clean_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)).strip()
    text = str(value).strip()
    if text.lower() in {"nan", "none", "nat"}:
        return ""
    # Collapse accidental double internal spaces while preserving single spaces
    return re.sub(r"\s{2,}", " ", text)


def _normalize_reg_no(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, (int,)):
        return str(value).strip()
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value)).strip()
        return str(value).strip()
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _normalize_date(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "nat"}:
        return ""
    # Parse ISO or common DD-MM-YYYY / YYYY-MM-DD formats safely
    try:
        parsed = pd.to_datetime(text, format="mixed", dayfirst=False)
        if not pd.isna(parsed):
            return parsed.date().isoformat()
    except Exception:
        pass
    return text


def get_excel_sheet_names(source: Path | str | bytes | BinaryIO) -> list[str]:
    """Return worksheet names from an Excel workbook path, bytes, or file-like object."""
    if isinstance(source, (str, Path)):
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    elif isinstance(source, bytes):
        wb = openpyxl.load_workbook(io.BytesIO(source), read_only=True, data_only=True)
    else:
        source.seek(0)
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
        source.seek(0)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def read_excel_sheet(
    source: Path | str | bytes | BinaryIO,
    sheet_name: Optional[str] = None,
) -> tuple[pd.DataFrame, str]:
    """Read an Excel worksheet cleanly without coercing IDs into floats."""
    sheets = get_excel_sheet_names(source)
    if not sheets:
        raise ValueError("The uploaded Excel workbook contains no worksheets.")
    selected = sheet_name if sheet_name and sheet_name in sheets else sheets[0]

    if isinstance(source, bytes):
        buf: Any = io.BytesIO(source)
    elif isinstance(source, (str, Path)):
        buf = source
    else:
        source.seek(0)
        buf = source

    df = pd.read_excel(buf, sheet_name=selected, engine="openpyxl", dtype=object)
    # Drop completely empty rows and unnamed completely empty columns
    df = df.dropna(how="all")
    df.columns = [str(col).strip() for col in df.columns]
    valid_cols = [
        col for col in df.columns
        if not (col.lower().startswith("unnamed:") and df[col].isna().all())
    ]
    df = df[valid_cols].reset_index(drop=True)
    if not isinstance(source, (str, Path, bytes)):
        source.seek(0)
    return df, selected


def auto_detect_column_mapping(columns: list[str]) -> dict[str, Optional[str]]:
    """Map canonical ULTRON fields (and optional course_name) to detected workbook columns."""
    normalized_cols = {_normalize_header(c): c for c in columns}
    mapping: dict[str, Optional[str]] = {}
    used_cols: set[str] = set()

    for canonical, aliases in config.COLUMN_ALIASES.items():
        matched_col: Optional[str] = None
        for alias in aliases:
            norm_alias = _normalize_header(alias)
            if norm_alias in normalized_cols and normalized_cols[norm_alias] not in used_cols:
                matched_col = normalized_cols[norm_alias]
                break
        if matched_col is None:
            # Soft substring fallback
            for norm_col, orig_col in normalized_cols.items():
                if orig_col in used_cols:
                    continue
                if any(_normalize_header(a) == norm_col for a in aliases):
                    matched_col = orig_col
                    break
        mapping[canonical] = matched_col
        if matched_col:
            used_cols.add(matched_col)

    return mapping


def validate_and_transform_dataframe(
    df: pd.DataFrame,
    *,
    column_mapping: dict[str, Optional[str]],
    default_course_name: str = config.DEFAULT_COURSE_NAME,
) -> dict[str, Any]:
    """Validate rows, detect duplicates/missing values, and extract structured student records."""
    missing_required_mappings = [
        col for col in config.CANONICAL_COLUMNS if not column_mapping.get(col)
    ]
    if missing_required_mappings:
        return {
            "valid": False,
            "records": [],
            "extra_columns": [],
            "duplicate_reg_nos": [],
            "duplicate_emails": [],
            "missing_value_cells": 0,
            "missing_by_column": {},
            "validation_errors": [
                f"Missing column mapping for required field(s): {', '.join(missing_required_mappings)}"
            ],
            "total_rows": len(df),
        }

    mapped_source_cols = {v for v in column_mapping.values() if v}
    extra_columns = [c for c in df.columns if c not in mapped_source_cols]

    records: list[dict[str, Any]] = []
    validation_errors: list[str] = []
    missing_by_column: dict[str, int] = {col: 0 for col in config.CANONICAL_COLUMNS}
    missing_value_cells = 0

    seen_reg: dict[str, int] = {}
    seen_email: dict[str, int] = {}
    duplicate_reg_nos: list[str] = []
    duplicate_emails: list[str] = []

    for idx, row in df.iterrows():
        excel_row_num = int(idx) + 2  # 1-based + header row
        name = _clean_text(row.get(column_mapping["name"]))
        reg_no = _normalize_reg_no(row.get(column_mapping["reg_no"]))
        college_email = normalize_email(_clean_text(row.get(column_mapping["college_email"])))
        start_date = _normalize_date(row.get(column_mapping["start_date"]))
        end_date = _normalize_date(row.get(column_mapping["end_date"]))
        department = _clean_text(row.get(column_mapping["department"]))
        college = _clean_text(row.get(column_mapping["college"]))

        course_col = column_mapping.get("course_name")
        course_name = _clean_text(row.get(course_col)) if course_col else ""
        if not course_name:
            course_name = default_course_name

        field_values = {
            "name": name,
            "reg_no": reg_no,
            "college_email": college_email,
            "start_date": start_date,
            "end_date": end_date,
            "department": department,
            "college": college,
        }
        row_missing = False
        for field_key, val in field_values.items():
            if not val:
                missing_by_column[field_key] += 1
                missing_value_cells += 1
                row_missing = True

        if row_missing:
            validation_errors.append(f"Row {excel_row_num}: contains missing required field(s).")

        if reg_no and not is_valid_reg_no(reg_no):
            validation_errors.append(f"Row {excel_row_num}: invalid register number '{reg_no}'.")
        if college_email and not is_valid_email(college_email):
            validation_errors.append(f"Row {excel_row_num}: invalid college email '{college_email}'.")

        reg_key = reg_no.upper()
        if reg_key:
            if reg_key in seen_reg:
                duplicate_reg_nos.append(reg_no)
                validation_errors.append(
                    f"Row {excel_row_num}: duplicate Reg no '{reg_no}' (first seen on row {seen_reg[reg_key]})."
                )
                continue
            seen_reg[reg_key] = excel_row_num

        if college_email:
            if college_email in seen_email:
                duplicate_emails.append(college_email)
                validation_errors.append(
                    f"Row {excel_row_num}: duplicate College G-mail id '{college_email}' (first seen on row {seen_email[college_email]})."
                )
            else:
                seen_email[college_email] = excel_row_num

        if not (name and reg_no and college_email and start_date and end_date and department and college):
            continue

        extras: dict[str, str] = {}
        for extra_col in extra_columns:
            extra_val = _clean_text(row.get(extra_col))
            if extra_val:
                extras[extra_col] = extra_val

        records.append(
            {
                "name": name,
                "reg_no": reg_no,
                "college_email": college_email,
                "start_date": start_date,
                "end_date": end_date,
                "department": department,
                "college": college,
                "course_name": course_name,
                "extra_attributes": extras,
            }
        )

    is_valid = len(records) > 0 and len(duplicate_reg_nos) == 0 and missing_value_cells == 0 and len(validation_errors) == 0
    return {
        "valid": is_valid,
        "has_importable_records": len(records) > 0,
        "records": records,
        "extra_columns": extra_columns,
        "duplicate_reg_nos": sorted(set(duplicate_reg_nos)),
        "duplicate_emails": sorted(set(duplicate_emails)),
        "missing_value_cells": missing_value_cells,
        "missing_by_column": missing_by_column,
        "validation_errors": validation_errors,
        "total_rows": len(df),
    }


def analyze_import_diff(db: DatabaseManager, records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare validated Excel records against existing SQLite student records before confirmation."""
    existing_list = db.list_students(include_inactive=True)
    existing_by_reg = {s["reg_no"].strip().upper(): s for s in existing_list}

    new_records: list[dict[str, Any]] = []
    modified_records: list[dict[str, Any]] = []
    unchanged_records: list[dict[str, Any]] = []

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
        if reg_key not in existing_by_reg:
            new_records.append(rec)
            continue

        old = existing_by_reg[reg_key]
        diffs: dict[str, dict[str, Any]] = {}
        for field in compare_fields:
            old_val = old.get(field)
            new_val = rec.get(field)
            if old_val != new_val:
                diffs[field] = {"old": old_val, "new": new_val}
        if diffs:
            modified_records.append(
                {
                    "reg_no": rec["reg_no"],
                    "name": rec["name"],
                    "changes": diffs,
                }
            )
        else:
            unchanged_records.append(rec)

    incoming_regs = {r["reg_no"].strip().upper() for r in records}
    retained_only_in_db = [
        {"reg_no": s["reg_no"], "name": s["name"]}
        for reg_key, s in existing_by_reg.items()
        if reg_key not in incoming_regs
    ]

    return {
        "new_count": len(new_records),
        "modified_count": len(modified_records),
        "unchanged_count": len(unchanged_records),
        "retained_existing_count": len(retained_only_in_db),
        "new_records": new_records,
        "modified_records": modified_records,
        "retained_only_in_db": retained_only_in_db,
    }


def create_workbook_backup(
    *,
    source_bytes: Optional[bytes] = None,
    source_path: Optional[Path] = None,
    original_filename: str,
    backups_dir: Path = config.BACKUPS_DIR,
) -> str:
    """Save a timestamped backup copy of an imported Excel workbook."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", Path(original_filename).name)
    backup_file = backups_dir / f"{stamp}__{safe_name}"
    if source_bytes is not None:
        backup_file.write_bytes(source_bytes)
    elif source_path is not None and source_path.exists():
        shutil.copy2(source_path, backup_file)
    else:
        raise ValueError("Either source_bytes or an existing source_path is required to create a backup.")
    return str(backup_file)


def bootstrap_initial_workbook_if_empty(
    db: DatabaseManager,
    workbook_path: Path = config.DEFAULT_WORKBOOK_PATH,
) -> Optional[dict[str, Any]]:
    """Seed SQLite from the provided default Excel workbook when the students table is empty."""
    if db.list_students(include_inactive=True):
        return None
    if not workbook_path.exists():
        return None

    df, sheet_name = read_excel_sheet(workbook_path)
    mapping = auto_detect_column_mapping(list(df.columns))
    validation = validate_and_transform_dataframe(
        df,
        column_mapping=mapping,
        default_course_name=config.DEFAULT_COURSE_NAME,
    )
    if not validation["has_importable_records"]:
        return None

    backups_dir = (
        db.db_path.parent / "backups"
        if str(db.db_path) != ":memory:"
        else config.BACKUPS_DIR
    )
    backup_path = create_workbook_backup(
        source_path=workbook_path,
        original_filename=workbook_path.name,
        backups_dir=backups_dir,
    )
    cleaned_mapping = {k: v for k, v in mapping.items() if v}
    return db.commit_import_records(
        records=validation["records"],
        filename=workbook_path.name,
        sheet_name=sheet_name,
        backup_path=backup_path,
        course_name=config.DEFAULT_COURSE_NAME,
        column_mapping=cleaned_mapping,
        extra_columns=validation["extra_columns"],
        duplicate_count=len(validation["duplicate_reg_nos"]),
        missing_value_count=validation["missing_value_cells"],
        validation_errors=validation["validation_errors"],
        is_complete_college_dataset=False,
        imported_by=None,
        actor_email="system_bootstrap",
        notes="Initial automatic load from IDM coimbatore_AIDS-A.xlsx",
    )


def students_to_export_dataframe(
    students: list[dict[str, Any]],
    *,
    include_emails: bool = True,
) -> pd.DataFrame:
    """Convert student records into an ordered DataFrame matching workbook headers plus Course."""
    rows: list[dict[str, Any]] = []
    for s in students:
        row: dict[str, Any] = {
            "Name": s["name"],
            "Reg no": s["reg_no"],
            "College G-mail id": s["college_email"] if include_emails else "[Restricted]",
            "start date": s["start_date"],
            "End date": s["end_date"],
            "Department": s["department"],
            "College": s["college"],
            "Course": s.get("course_name") or config.DEFAULT_COURSE_NAME,
        }
        extras = s.get("extra_attributes") or {}
        if isinstance(extras, dict):
            for k, v in extras.items():
                row[k] = v
        rows.append(row)
    return pd.DataFrame(rows)


def export_students_csv_bytes(students: list[dict[str, Any]], *, include_emails: bool = True) -> bytes:
    """Export authorized student records to UTF-8 CSV bytes."""
    df = students_to_export_dataframe(students, include_emails=include_emails)
    return df.to_csv(index=False).encode("utf-8")


def export_students_excel_bytes(students: list[dict[str, Any]], *, include_emails: bool = True) -> bytes:
    """Export authorized student records to an Excel (.xlsx) workbook in memory."""
    df = students_to_export_dataframe(students, include_emails=include_emails)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Sheet1", index=False)
    output.seek(0)
    return output.getvalue()

