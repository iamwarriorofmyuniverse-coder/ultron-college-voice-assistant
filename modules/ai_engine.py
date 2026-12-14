"""ULTRON Natural-Language Understanding (Gemini Structured Output + Deterministic Fallback) & Response Orchestrator."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional

from google import genai
from pydantic import BaseModel, Field

import config
from database.db_manager import DatabaseManager
from modules.permission_engine import PermissionEngine, VALID_INTENTS, VALID_STUDENT_FIELDS
from modules.query_engine import QueryEngine, QueryPlan


class StructuredQueryPlanSchema(BaseModel):
    """Strict schema returned by Gemini NLU — never contains raw SQL."""

    intent: Literal[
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
    ] = Field(description="One of the predefined ULTRON backend query intents.")
    requested_fields: list[str] = Field(
        default_factory=list,
        description="Optional subset of valid student columns: name, reg_no, college_email, start_date, end_date, department, college, course_name.",
    )
    target_reg_no: Optional[str] = Field(
        default=None,
        description="Register number mentioned by the user, if searching or requesting a specific student.",
    )
    target_name: Optional[str] = Field(
        default=None,
        description="Student name mentioned by the user, if searching or requesting a specific student.",
    )
    department_filter: Optional[str] = Field(
        default=None,
        description="Department name or abbreviation (e.g. AIDS, B.tech AI and DS) mentioned by the user.",
    )
    unavailable_topic: Optional[str] = Field(
        default=None,
        description="Topic requested if it does not exist in the schema (e.g., attendance, marks, cgpa, semester, year, admission status).",
    )


WAKE_PHRASE_PATTERN = re.compile(
    r"^\s*(?:hey[\s,]+ultron|hi[\s,]+ultron|hello[\s,]+ultron|ok[\s,]+ultron|ultron)\b[\s,.:!?-]*",
    re.IGNORECASE,
)


def strip_wake_phrase(text: str) -> tuple[str, bool]:
    """Strip optional leading 'Hey ULTRON' wake phrase and return (cleaned_text, wake_detected)."""
    raw = (text or "").strip()
    match = WAKE_PHRASE_PATTERN.match(raw)
    if match:
        remainder = raw[match.end():].strip()
        return remainder, True
    return raw, False


class AIEngine:
    """Orchestrates NLU, permission validation, parameterized SQLite execution, and response generation."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        api_key: Optional[str] = None,
        enable_gemini: bool = True,
    ) -> None:
        self.db = db
        self.permission_engine = PermissionEngine(db)
        self.query_engine = QueryEngine(db)
        self.api_key = (api_key if api_key is not None else config.GEMINI_API_KEY).strip()
        self.enable_gemini = enable_gemini and bool(self.api_key)
        self._client: Optional[genai.Client] = None

    def _get_client(self) -> Optional[genai.Client]:
        if not self.enable_gemini or not self.api_key:
            return None
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def handle_question(
        self,
        *,
        question: str,
        user_context: dict[str, Any],
        session_id: str,
        input_mode: str = "text",
        conversation_history: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        """Process a user text or voice question end-to-end securely."""
        user = (user_context or {}).get("user") or {}
        user_id = user.get("id")
        role = user.get("role", "unknown")
        email = user.get("email", "unknown")

        cleaned_query, wake_detected = strip_wake_phrase(question)
        if not cleaned_query:
            if wake_detected:
                cleaned_query = "hello"
            else:
                return {
                    "ok": False,
                    "intent": "GREETING_OR_HELP",
                    "answer": "Please say or type a question for ULTRON.",
                    "data": None,
                    "wake_detected": wake_detected,
                    "authorized": True,
                }

        history = (
            conversation_history
            if conversation_history is not None
            else (self.db.get_conversation_history(user_id=int(user_id), session_id=session_id, limit=8) if user_id else [])
        )

        # 1. Language Understanding -> Structured QueryPlan (Gemini with deterministic fallback)
        plan, nlu_source = self._understand_question(
            query=cleaned_query,
            role=role,
            history=history,
        )

        # 2. Backend Permission Validation (NEVER delegated to Gemini)
        decision = self.permission_engine.authorize_intent(
            user_context=user_context,
            intent=plan.intent,
            target_reg_no=plan.target_reg_no,
            target_name=plan.target_name,
            requested_fields=plan.requested_fields,
            input_mode=input_mode,
        )

        # 3. Parameterized SQLite Query Execution
        exec_result = self.query_engine.execute(
            plan=plan,
            decision=decision,
            user_context=user_context,
        )

        # 4. Natural-Language Answer Generation
        #    Personal records & denials are formatted strictly locally.
        #    Aggregated statistics can be naturally summarized via Gemini (only aggregates sent!).
        answer = exec_result["local_answer"]
        response_source = "local"
        if (
            exec_result.get("ok")
            and not exec_result.get("is_personal")
            and plan.intent in {
                "GET_TOTAL_COUNT",
                "GET_UNIQUE_REG_COUNT",
                "GET_DEPARTMENT_STATS",
                "GET_COLLEGE_INFO",
                "GET_COURSE_INFO",
                "GET_DATE_DISTRIBUTION",
                "CHECK_DUPLICATES_AND_MISSING",
                "GET_LATEST_IMPORT_INFO",
            }
        ):
            gemini_answer = self._format_aggregated_answer_with_gemini(
                question=cleaned_query,
                intent=plan.intent,
                aggregated_data=exec_result.get("data") or {},
                fallback_answer=answer,
            )
            if gemini_answer:
                answer = gemini_answer
                response_source = "gemini"

        # 5. Persist conversation turn & audit log
        if user_id:
            self.db.save_message(
                user_id=int(user_id),
                session_id=session_id,
                role="user",
                content=question.strip(),
                intent=plan.intent,
                input_mode=input_mode,
                metadata={"wake_detected": wake_detected},
            )
            self.db.save_message(
                user_id=int(user_id),
                session_id=session_id,
                role="assistant",
                content=answer,
                intent=plan.intent,
                input_mode=input_mode,
                metadata={
                    "authorized": decision.allowed,
                    "nlu_source": nlu_source,
                    "response_source": response_source,
                    "table_records": exec_result.get("table_records"),
                    "export_ready": bool(exec_result.get("export_records")),
                },
            )

        self.db.log_event(
            action="AI_QUERY",
            user_id=user_id,
            actor_email=email,
            actor_role=role,
            target=plan.intent,
            status="success" if decision.allowed else "denied",
            details=f"mode={input_mode}; nlu={nlu_source}; resp={response_source}",
        )

        return {
            "ok": exec_result.get("ok", False),
            "authorized": decision.allowed,
            "intent": plan.intent,
            "answer": answer,
            "data": exec_result.get("data"),
            "table_records": exec_result.get("table_records"),
            "export_records": exec_result.get("export_records"),
            "wake_detected": wake_detected,
            "nlu_source": nlu_source,
            "response_source": response_source,
        }

    # ------------------------------------------------------------------
    # NLU: Gemini Structured Output + Deterministic Rule-Based Fallback
    # ------------------------------------------------------------------
    def _understand_question(
        self,
        *,
        query: str,
        role: str,
        history: list[dict[str, Any]],
    ) -> tuple[QueryPlan, str]:
        # First check high-confidence deterministic security / unavailable guards & explicit patterns,
        # and use Gemini for general natural language & subtle follow-up intent classification.
        fallback_plan = self._rule_based_parse(query=query, role=role, history=history)

        client = self._get_client()
        if not client:
            return fallback_plan, "deterministic"

        recent_context = []
        for msg in history[-6:]:
            recent_context.append(
                {
                    "role": msg.get("role"),
                    "intent": msg.get("intent"),
                    "content": str(msg.get("content", ""))[:240],
                }
            )

        system_instruction = (
            "You are the NLU parser for ULTRON, a college student records assistant.\n"
            "Available verified columns ONLY: name, reg_no, college_email, start_date, end_date, department, college, course_name.\n"
            "NEVER generate SQL. Output ONLY a JSON object matching the schema.\n"
            "Rules:\n"
            "- If user asks about attendance, marks, grades, CGPA, GPA, semester, year, fees, admission status, address, phone, or password, "
            "use intent='OUT_OF_SCOPE_OR_UNAVAILABLE' and set unavailable_topic.\n"
            "- If a student asks about their own profile or own details ('my register number', 'my department', 'my email', 'when does it end', 'my course', 'my college'), "
            "use GET_OWN_PROFILE or GET_OWN_FIELD (with requested_fields from the valid column list).\n"
            "- For staff or admin roles, general queries like 'what is the course name', 'what is the department name', or 'what is the college name' MUST use GET_COURSE_INFO, GET_DEPARTMENT_STATS, or GET_COLLEGE_INFO (NEVER GET_OWN_FIELD).\n"
            "- If user asks about total student count across the whole dataset -> GET_TOTAL_COUNT; unique register numbers -> GET_UNIQUE_REG_COUNT.\n"
            "- If user asks about department count or department name (e.g. 'how many students belong to AIDS', 'how many students are in AIDS', 'show their department') -> GET_DEPARTMENT_STATS (with department_filter set if a department is named).\n"
            "- If user asks for all student names -> LIST_STUDENT_NAMES; all student records/list -> LIST_STUDENT_RECORDS.\n"
            "- If user searches a specific register number or short roll/reg suffix (e.g. 'Reg no 71052508022' or 'Reg no 22') -> SEARCH_STUDENT_BY_REG_NO (set target_reg_no).\n"
            "- If user searches a specific student name -> SEARCH_STUDENT_BY_NAME (set target_name).\n"
            "- If user asks about duplicates or missing values -> CHECK_DUPLICATES_AND_MISSING.\n"
            "- If user asks about latest Excel import -> GET_LATEST_IMPORT_INFO.\n"
            "- If user asks to upload updated workbook -> ADMIN_UPLOAD_GUIDANCE.\n"
            "- If user asks to export report -> ADMIN_EXPORT_REPORT.\n"
            "- If user asks about college name/info -> GET_COLLEGE_INFO; course name -> GET_COURSE_INFO; start/end date stats -> GET_DATE_DISTRIBUTION.\n"
            "- Use recent conversation turns for follow-ups like 'Show their department' or 'When does it end?'."
        )

        prompt_payload = json.dumps(
            {
                "authenticated_role_hint": role,
                "recent_conversation": recent_context,
                "current_question": query,
            },
            ensure_ascii=False,
        )

        try:
            interaction = client.interactions.create(
                model=config.GEMINI_TEXT_MODEL,
                system_instruction=system_instruction,
                input=prompt_payload,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": StructuredQueryPlanSchema.model_json_schema(),
                },
                store=False,
            )
            parsed = StructuredQueryPlanSchema.model_validate_json(interaction.output_text)
            valid_fields = [f for f in parsed.requested_fields if f in VALID_STUDENT_FIELDS]

            # Safety guard: if deterministic parser detected a clear reg_no or unavailable topic that Gemini missed
            if fallback_plan.intent == "OUT_OF_SCOPE_OR_UNAVAILABLE" and parsed.intent not in {
                "OUT_OF_SCOPE_OR_UNAVAILABLE",
                "UNAUTHORIZED_REQUEST",
            }:
                return fallback_plan, "deterministic_guard"

            resolved_intent = parsed.intent if parsed.intent in VALID_INTENTS else fallback_plan.intent
            resolved_fields = valid_fields or fallback_plan.requested_fields

            # Normalize staff/admin dataset-level field questions away from GET_OWN_FIELD
            if role in {"staff", "admin"} and resolved_intent in {"GET_OWN_FIELD", "GET_OWN_PROFILE"}:
                ql = query.lower()
                if "course_name" in resolved_fields or "course" in ql:
                    resolved_intent = "GET_COURSE_INFO"
                elif "department" in resolved_fields or "department" in ql:
                    resolved_intent = "GET_DEPARTMENT_STATS"
                elif "college" in resolved_fields or "college" in ql:
                    resolved_intent = "GET_COLLEGE_INFO"

            return (
                QueryPlan(
                    intent=resolved_intent,
                    requested_fields=resolved_fields,
                    target_reg_no=parsed.target_reg_no or fallback_plan.target_reg_no,
                    target_name=parsed.target_name or fallback_plan.target_name,
                    department_filter=parsed.department_filter or fallback_plan.department_filter,
                    unavailable_topic=parsed.unavailable_topic or fallback_plan.unavailable_topic,
                ),
                "gemini",
            )
        except Exception:
            return fallback_plan, "deterministic_fallback"

    def _rule_based_parse(
        self,
        *,
        query: str,
        role: str,
        history: list[dict[str, Any]],
    ) -> QueryPlan:
        """Deterministic NLU fallback supporting all spec queries and follow-up turns."""
        q = query.strip()
        ql = q.lower()

        # Greetings / help
        if re.fullmatch(r"(hi|hello|hey|help|who are you|what can you do|ultron)[!?. ]*", ql):
            return QueryPlan(intent="GREETING_OR_HELP")

        # Unavailable / non-existent attributes (never fabricate!)
        unavailable_keywords = (
            ("attendance", "attendance"),
            ("cgpa", "CGPA"),
            ("gpa", "GPA"),
            ("marks", "marks or grades"),
            ("grade", "grades"),
            ("score", "exam scores"),
            ("semester", "semester"),
            ("admission", "admission status"),
            ("fee", "fee status"),
            ("hostel", "hostel details"),
            ("phone", "phone number"),
            ("mobile", "mobile number"),
            ("address", "home address"),
            ("dob", "date of birth"),
            ("birth", "date of birth"),
            ("backlogs", "backlog history"),
            ("arrear", "arrear status"),
        )
        for kw, topic in unavailable_keywords:
            if re.search(rf"\b{re.escape(kw)}s?\b", ql):
                return QueryPlan(intent="OUT_OF_SCOPE_OR_UNAVAILABLE", unavailable_topic=topic)

        # Follow-up context extraction
        last_assistant_intent: Optional[str] = None
        for msg in reversed(history):
            if msg.get("role") == "assistant" and msg.get("intent"):
                last_assistant_intent = msg.get("intent")
                break

        # Detect register number literal (full 7-14 digits, or explicit short 'Reg no 22')
        reg_match = re.search(r"\b(\d{7,14})\b", q)
        if not reg_match:
            reg_match = re.search(
                r"\b(?:reg(?:ister|istration)?\s*(?:no|number)?)\s*(?:is|for|of|:|#)?\s*(\d{1,6})\b",
                q,
                re.IGNORECASE,
            )
        extracted_reg = reg_match.group(1) if reg_match else None

        # Admin / Import / Export / Data Quality
        if any(w in ql for w in ("latest excel", "latest import", "last import", "import info", "import history", "uploaded workbook")):
            return QueryPlan(intent="GET_LATEST_IMPORT_INFO")
        if any(w in ql for w in ("upload an updated", "upload updated", "upload excel", "import new excel", "update student database")):
            return QueryPlan(intent="ADMIN_UPLOAD_GUIDANCE")
        if any(w in ql for w in ("export", "download report", "student report")):
            return QueryPlan(intent="ADMIN_EXPORT_REPORT")
        if any(w in ql for w in ("duplicate", "missing value", "missing values", "null value", "data quality")):
            return QueryPlan(intent="CHECK_DUPLICATES_AND_MISSING")

        # Personal / "my" queries (or Student follow-ups like "when does it end?")
        has_personal_pronoun = bool(re.search(r"\b(my|me|i|mine)\b", ql))
        is_student_followup_end = (
            role == "student"
            and last_assistant_intent in {"GET_OWN_FIELD", "GET_OWN_PROFILE"}
            and ("end" in ql or "when does it" in ql or "finish" in ql)
        )

        # Check if user explicitly mentions ANOTHER student's name or reg_no even as student
        if extracted_reg and not has_personal_pronoun:
            return QueryPlan(intent="SEARCH_STUDENT_BY_REG_NO", target_reg_no=extracted_reg)
        if extracted_reg and has_personal_pronoun and ("of" in ql or "for" in ql):
            return QueryPlan(intent="SEARCH_STUDENT_BY_REG_NO", target_reg_no=extracted_reg)

        if has_personal_pronoun or is_student_followup_end:
            fields: list[str] = []
            if any(w in ql for w in ("profile", "all my detail", "my details", "my record", "about me")):
                return QueryPlan(intent="GET_OWN_PROFILE")
            if any(w in ql for w in ("register number", "reg no", "regno", "registration number")):
                fields.append("reg_no")
            if any(w in ql for w in ("email", "gmail", "g-mail", "mail id")):
                fields.append("college_email")
            if "department" in ql or "dept" in ql or "branch" in ql:
                fields.append("department")
            if "college" in ql and "email" not in ql:
                fields.append("college")
            if "course" in ql or "subject" in ql:
                fields.append("course_name")
            if "start" in ql:
                fields.append("start_date")
            if "end" in ql or "finish" in ql:
                fields.append("end_date")
            if "name" in ql and not fields:
                fields.append("name")
            if fields:
                return QueryPlan(intent="GET_OWN_FIELD", requested_fields=fields)
            return QueryPlan(intent="GET_OWN_PROFILE")

        # Staff / Admin dataset-level queries
        if "unique" in ql and any(w in ql for w in ("reg", "register", "registration")):
            return QueryPlan(intent="GET_UNIQUE_REG_COUNT")

        if any(w in ql for w in ("how many student", "total student", "student count", "total record", "number of student", "how many record")):
            if any(w in ql for w in ("aids", "ai and ds", "ai & ds", "department", "belong to")):
                dept_filter = "AIDS" if "aids" in ql else None
                if not dept_filter:
                    m = re.search(r"(?:belong to|in|from)\s+([A-Za-z0-9 .&_-]+?)(?:\?|$)", q, re.IGNORECASE)
                    dept_filter = m.group(1).strip() if m else None
                return QueryPlan(intent="GET_DEPARTMENT_STATS", department_filter=dept_filter)
            return QueryPlan(intent="GET_TOTAL_COUNT")

        if any(w in ql for w in ("their department", "show department", "which department", "what is the department", "department name", "department statistics", "department distribution")):
            return QueryPlan(intent="GET_DEPARTMENT_STATS")

        if any(w in ql for w in ("college name", "what college", "which college", "college info", "college distribution")):
            return QueryPlan(intent="GET_COLLEGE_INFO")

        if any(w in ql for w in ("course name", "what course", "which course", "generative ai")):
            return QueryPlan(intent="GET_COURSE_INFO")

        if any(w in ql for w in ("start date", "end date", "date distribution", "period")):
            return QueryPlan(intent="GET_DATE_DISTRIBUTION")

        if any(w in ql for w in ("all student names", "list student names", "show student names", "names of all students")):
            return QueryPlan(intent="LIST_STUDENT_NAMES")

        if any(w in ql for w in ("all student records", "complete student list", "show all students", "all students", "student list", "entire student list")):
            return QueryPlan(intent="LIST_STUDENT_RECORDS")

        # Follow-up like "Show their department" or "List them"
        if last_assistant_intent in {"GET_TOTAL_COUNT", "LIST_STUDENT_RECORDS", "LIST_STUDENT_NAMES"}:
            if "department" in ql:
                return QueryPlan(intent="GET_DEPARTMENT_STATS")
            if "college" in ql:
                return QueryPlan(intent="GET_COLLEGE_INFO")
            if "course" in ql:
                return QueryPlan(intent="GET_COURSE_INFO")
            if "name" in ql or "list" in ql or "who" in ql:
                return QueryPlan(intent="LIST_STUDENT_NAMES")

        # Explicit search by register number or name
        if extracted_reg:
            return QueryPlan(intent="SEARCH_STUDENT_BY_REG_NO", target_reg_no=extracted_reg)

        name_search = re.search(
            r"(?:find|search|lookup|look up|get|show|about)\s+(?:for\s+)?(?:a\s+)?(?:student\s+)?(?:by\s+name\s+|named\s+)?([A-Za-z][A-Za-z .]{1,40})$",
            q.rstrip("?!. "),
            re.IGNORECASE,
        )
        if name_search:
            candidate = name_search.group(1).strip()
            stop_words = {"student", "students", "record", "records", "profile", "all", "department", "college"}
            if candidate.lower() not in stop_words:
                return QueryPlan(intent="SEARCH_STUDENT_BY_NAME", target_name=candidate)

        if any(w in ql for w in ("find student", "find a student", "search student", "search for a student")):
            cleaned_name = re.sub(
                r"^.*?(?:by\s+name|named)\s+",
                "",
                q.rstrip("?!. "),
                flags=re.IGNORECASE,
            ).strip()
            if cleaned_name == q.rstrip("?!. ").strip():
                cleaned_name = re.sub(
                    r"^.*?student\s+",
                    "",
                    cleaned_name,
                    flags=re.IGNORECASE,
                ).strip()
            if cleaned_name and len(cleaned_name) >= 2 and cleaned_name.lower() != ql:
                return QueryPlan(intent="SEARCH_STUDENT_BY_NAME", target_name=cleaned_name)

        return QueryPlan(intent="GREETING_OR_HELP")

    # ------------------------------------------------------------------
    # Aggregated response formatting via Gemini (zero raw PII sent)
    # ------------------------------------------------------------------
    def _format_aggregated_answer_with_gemini(
        self,
        *,
        question: str,
        intent: str,
        aggregated_data: dict[str, Any],
        fallback_answer: str,
    ) -> Optional[str]:
        client = self._get_client()
        if not client:
            return None

        system_instruction = (
            "You are ULTRON, an intelligent college assistant.\n"
            "Rewrite the verified database statistics below into a clear, concise, factual answer (2-4 sentences) suitable for both chat display and text-to-speech.\n"
            "STRICT RULES:\n"
            "- Use ONLY the facts and numbers provided in aggregated_data.\n"
            "- NEVER invent or estimate any numbers, courses, departments, or student attributes.\n"
            "- If single_department_only is true, state clearly that the dataset contains only one department.\n"
            "- If dataset_complete_confirmed is false, briefly note that the numbers reflect the imported workbook rather than the entire college unless confirmed by an administrator."
        )
        payload = json.dumps(
            {
                "question": question,
                "intent": intent,
                "aggregated_data": aggregated_data,
            },
            ensure_ascii=False,
        )
        try:
            interaction = client.interactions.create(
                model=config.GEMINI_TEXT_MODEL,
                system_instruction=system_instruction,
                input=payload,
                store=False,
            )
            text = (interaction.output_text or "").strip()
            return text if text else fallback_answer
        except Exception:
            return fallback_answer
