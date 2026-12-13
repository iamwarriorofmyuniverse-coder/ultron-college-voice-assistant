"""ULTRON AI Chatbot & Voice Assistant interface component."""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from database.db_manager import DatabaseManager
from modules.ai_engine import AIEngine
from modules.speech_to_text import SpeechToTextEngine
from modules.text_to_speech import TextToSpeechEngine, prepare_text_for_speech


def _render_markdown_safe_html(text: str) -> str:
    """Escape HTML safely and render basic bold/code/linebreaks for chat bubbles."""
    escaped = html.escape(text or "")
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = escaped.replace("\n", "<br>")
    return escaped


def _render_orb_and_waveform(*, state: str, label: str) -> None:
    is_active = state in {"listening", "processing", "speaking"}
    wave_cls = "active" if is_active else ""
    pill_cls = "active" if is_active else ""
    bars = "".join('<div class="ultron-wave-bar"></div>' for _ in range(8))
    st.markdown(
        f"""
        <div class="ultron-core-wrapper">
            <div class="ultron-orb-stage {html.escape(state)}">
                <div class="ultron-ring-outer"></div>
                <div class="ultron-ring-mid"></div>
                <div class="ultron-orb-core"></div>
            </div>
            <div class="ultron-waveform {wave_cls}">{bars}</div>
            <div class="ultron-status-pill {pill_cls}">{html.escape(label)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_browser_speech_widget(last_spoken_text: str, allow_wake_word: bool) -> None:
    """Optional browser Web Speech API wake-phrase monitor & browser speechSynthesis fallback."""
    safe_spoken = json.dumps(prepare_text_for_speech(last_spoken_text))
    wake_enabled_js = "true" if allow_wake_word else "false"
    components.html(
        f"""
        <div style="background: rgba(8, 18, 41, 0.85); border: 1px solid rgba(0,229,255,0.28); border-radius: 12px; padding: 10px 14px; color: #dbeafe; font-family: Inter, Segoe UI, sans-serif; font-size: 13px;">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                <div>
                    <span style="color:#00e5ff; font-weight:700;">Browser Voice Engine</span>
                    <span id="mic-state" style="margin-left:8px; padding:2px 8px; border-radius:999px; background:rgba(148,163,184,0.18); color:#cbd5e1; font-size:11px;">
                        Mic Inactive (Push-to-Talk Default)
                    </span>
                </div>
                <div style="display:flex; gap:6px; flex-wrap:wrap;">
                    <button id="wake-btn" onclick="toggleWakeMic()" style="cursor:pointer; background:#0f294a; color:#00e5ff; border:1px solid #00e5ff; border-radius:8px; padding:5px 10px; font-weight:600; display:{'inline-block' if allow_wake_word else 'none'};">
                        Start Wake-Phrase Mic
                    </button>
                    <button onclick="speakBrowser()" style="cursor:pointer; background:#0f294a; color:#bae6fd; border:1px solid rgba(0,229,255,0.45); border-radius:8px; padding:5px 10px; font-weight:600;">
                        Speak Latest (Browser TTS)
                    </button>
                </div>
            </div>
            <div id="transcript-box" style="margin-top:8px; color:#94a3b8; font-size:12px;">
                Optional: Click "Start Wake-Phrase Mic" in Chrome/Edge to test "Hey ULTRON" dictation, then paste into chat or use Push-to-Talk above.
            </div>
        </div>
        <script>
        const lastResponseText = {safe_spoken};
        const wakeSupported = {wake_enabled_js};
        let recognition = null;
        let isListening = false;

        function setMicState(text, active) {{
            const el = document.getElementById("mic-state");
            el.textContent = text;
            el.style.color = active ? "#00e5ff" : "#cbd5e1";
            el.style.background = active ? "rgba(0,229,255,0.18)" : "rgba(148,163,184,0.18)";
        }}

        function toggleWakeMic() {{
            if (!wakeSupported) return;
            const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
            const box = document.getElementById("transcript-box");
            const btn = document.getElementById("wake-btn");
            if (!SpeechRec) {{
                setMicState("Web Speech API unsupported in this browser", false);
                box.textContent = "Use the Push-to-Talk Microphone recorder above (supported in all browsers).";
                return;
            }}
            if (isListening && recognition) {{
                recognition.stop();
                isListening = false;
                btn.textContent = "Start Wake-Phrase Mic";
                setMicState("Mic Inactive", false);
                return;
            }}
            recognition = new SpeechRec();
            recognition.continuous = true;
            recognition.interimResults = true;
            recognition.lang = "en-US";
            recognition.onstart = function() {{
                isListening = true;
                btn.textContent = "Stop Wake-Phrase Mic";
                setMicState("Listening for 'Hey ULTRON'...", true);
            }};
            recognition.onresult = function(event) {{
                let full = "";
                for (let i = event.resultIndex; i < event.results.length; i++) {{
                    full += event.results[i][0].transcript;
                }}
                box.innerHTML = "<strong style='color:#00e5ff;'>Heard:</strong> " + full + " <span style='color:#7dd3fc;'>(Copy or use Push-to-Talk above to submit audio)</span>";
            }};
            recognition.onerror = function(ev) {{
                isListening = false;
                btn.textContent = "Start Wake-Phrase Mic";
                setMicState("Mic Inactive (" + ev.error + ")", false);
            }};
            recognition.onend = function() {{
                isListening = false;
                btn.textContent = "Start Wake-Phrase Mic";
                setMicState("Mic Inactive", false);
            }};
            try {{
                recognition.start();
            }} catch (e) {{
                setMicState("Mic permission required", false);
            }}
        }}

        function speakBrowser() {{
            if (!("speechSynthesis" in window)) return;
            window.speechSynthesis.cancel();
            if (!lastResponseText) return;
            const utter = new SpeechSynthesisUtterance(lastResponseText);
            utter.rate = 1.0;
            utter.pitch = 0.95;
            window.speechSynthesis.speak(utter);
        }}
        </script>
        """,
        height=105,
    )


def _quick_prompts_for_role(role: str) -> list[str]:
    if role == "student":
        return [
            "Hey Ultron, what is my register number?",
            "What is my department?",
            "What is my college email?",
            "When does my recorded period start?",
            "When does it end?",
            "Show my profile.",
            "What is my course?",
        ]
    if role == "staff":
        return [
            "Hey Ultron, how many students are in this dataset?",
            "How many students belong to AIDS?",
            "Show their department.",
            "Show all student names.",
            "Find student 71052508001",
            "What is the college name?",
            "How many unique register numbers are available?",
        ]
    return [
        "What is the total student count?",
        "Show the complete student list.",
        "How many duplicate records exist?",
        "Are there missing values?",
        "Show the latest Excel import information.",
        "Export the student report.",
    ]


def render_chatbot_interface(
    *,
    db: DatabaseManager,
    user_context: dict[str, Any],
    ai_engine: AIEngine,
    stt_engine: SpeechToTextEngine,
    tts_engine: TextToSpeechEngine,
) -> None:
    """Render the interactive ULTRON voice and text chatbot."""
    user = user_context["user"]
    user_id = int(user["id"])
    role = user["role"]
    session_id = st.session_state.get("ultron_chat_session_id", f"chat-{user_id}")

    voice_allowed = True
    if role == "staff":
        perms = user_context.get("staff_permissions") or {}
        voice_allowed = bool(perms.get("can_use_voice", True))

    col_orb, col_controls = st.columns([1.05, 2.35], gap="medium")

    orb_state = st.session_state.get("ultron_orb_state", "idle")
    orb_label = st.session_state.get("ultron_orb_label", "STANDBY • MICROPHONE INACTIVE")

    with col_orb:
        _render_orb_and_waveform(state=orb_state, label=orb_label)
        voice_reply_enabled = st.toggle(
            "Spoken Voice Responses (TTS)",
            value=st.session_state.get("ultron_tts_enabled", True),
            key="ultron_tts_enabled",
            disabled=not voice_allowed,
        )
        if st.button("🗑️ Clear Conversation", width="stretch", key="clear_conv_btn"):
            db.clear_conversation_history(user_id=user_id, session_id=session_id)
            st.session_state.pop("ultron_latest_audio", None)
            st.session_state.pop("ultron_latest_table", None)
            st.session_state["ultron_orb_state"] = "idle"
            st.session_state["ultron_orb_label"] = "STANDBY • CONVERSATION CLEARED"
            st.rerun()

    with col_controls:
        st.markdown("### ULTRON Voice & Text Console")
        st.caption(
            f"Wake phrase supported: **Hey ULTRON** • Active Role: `{role.upper()}` • Push-to-Talk default (mic inactive unless recording)."
        )

        # Quick suggestion chips
        prompts = _quick_prompts_for_role(role)
        selected_quick = st.selectbox(
            "Quick Example Queries",
            options=["-- Select an example question --"] + prompts,
            key=f"quick_prompt_select_{role}",
        )
        if selected_quick != "-- Select an example question --":
            if st.button("Ask Selected Question", key="ask_quick_btn"):
                _process_query_and_tts(
                    question=selected_quick,
                    input_mode="text",
                    db=db,
                    user_context=user_context,
                    session_id=session_id,
                    ai_engine=ai_engine,
                    tts_engine=tts_engine,
                    speak=voice_reply_enabled and voice_allowed,
                )
                st.rerun()

        # Push-to-talk Microphone Recorder
        if voice_allowed:
            audio_recording = st.audio_input(
                "🎙️ Push-to-Talk Voice Command (Click to record, click again to stop)",
                key="ultron_push_to_talk",
            )
            if audio_recording is not None:
                raw_bytes = audio_recording.getvalue()
                audio_hash = hashlib.sha256(raw_bytes).hexdigest()
                if audio_hash != st.session_state.get("ultron_last_audio_hash"):
                    st.session_state["ultron_last_audio_hash"] = audio_hash
                    with st.spinner("ULTRON is transcribing your voice command..."):
                        ok, transcript, stt_src = stt_engine.transcribe_audio_bytes(
                            raw_bytes,
                            mime_type="audio/wav",
                        )
                    if ok:
                        st.info(f"🎤 Recognized ({stt_src}): **{transcript}**")
                        _process_query_and_tts(
                            question=transcript,
                            input_mode="voice",
                            db=db,
                            user_context=user_context,
                            session_id=session_id,
                            ai_engine=ai_engine,
                            tts_engine=tts_engine,
                            speak=voice_reply_enabled and voice_allowed,
                        )
                        st.rerun()
                    else:
                        st.warning(transcript)
        else:
            st.warning("Voice input/output is currently disabled for your Staff account by the Administrator.")

    st.markdown("---")

    # Conversation History Display (User right, ULTRON left)
    history = db.get_conversation_history(user_id=user_id, session_id=session_id, limit=40)
    if not history:
        st.markdown(
            """
            <div class="chat-row assistant">
                <div class="chat-bubble assistant">
                    <div class="chat-meta">ULTRON • READY</div>
                    Hello! Say <strong>Hey ULTRON</strong> or type your question below. I only report verified records authorized for your role.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        for idx, msg in enumerate(history):
            is_user = msg["role"] == "user"
            row_cls = "user" if is_user else "assistant"
            meta_label = (
                f"YOU • {msg.get('input_mode', 'text').upper()}"
                if is_user
                else f"ULTRON • {msg.get('intent') or 'RESPONSE'}"
            )
            body_html = _render_markdown_safe_html(msg["content"])
            st.markdown(
                f"""
                <div class="chat-row {row_cls}">
                    <div class="chat-bubble {row_cls}">
                        <div class="chat-meta">{html.escape(meta_label)}</div>
                        {body_html}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if not is_user and voice_allowed:
                if st.button("🔊 Play Voice", key=f"tts_replay_{msg['id']}_{idx}"):
                    audio_bytes, mime, eng = tts_engine.synthesize_speech(msg["content"])
                    if audio_bytes:
                        st.session_state["ultron_latest_audio"] = (audio_bytes, mime, eng)
                        st.session_state["ultron_orb_state"] = "speaking"
                        st.session_state["ultron_orb_label"] = f"SPEAKING • {eng.upper()}"
                        st.rerun()
                    else:
                        st.warning("Server audio synthesis unavailable; use 'Speak Latest (Browser TTS)' below.")

    # Autoplay latest synthesized audio response
    latest_audio = st.session_state.get("ultron_latest_audio")
    if latest_audio and voice_allowed:
        audio_bytes, mime, eng = latest_audio
        st.caption(f"🔊 Spoken Response Audio ({eng})")
        st.audio(audio_bytes, format=mime or "audio/wav", autoplay=True)

    # Display table / CSV export if latest query returned tabular records
    latest_table = st.session_state.get("ultron_latest_table")
    if latest_table:
        df_res = pd.DataFrame(latest_table)
        st.markdown("#### Retrieved Database Records")
        st.dataframe(df_res, width="stretch", hide_index=True)
        csv_bytes = df_res.to_csv(index=False).encode("utf-8")
        st.download_button(
            "⬇️ Download Result CSV",
            data=csv_bytes,
            file_name="ultron_query_results.csv",
            mime="text/csv",
        )

    # Text Input Bar
    with st.form("ultron_text_chat_form", clear_on_submit=True):
        c_in, c_btn = st.columns([5, 1])
        with c_in:
            typed_question = st.text_input(
                "Ask ULTRON",
                placeholder="Type a question (e.g., 'Hey Ultron, what is my register number?' or 'How many students belong to AIDS?')",
                label_visibility="collapsed",
            )
        with c_btn:
            send_clicked = st.form_submit_button("Send ➤", width="stretch")

    if send_clicked and typed_question.strip():
        _process_query_and_tts(
            question=typed_question.strip(),
            input_mode="text",
            db=db,
            user_context=user_context,
            session_id=session_id,
            ai_engine=ai_engine,
            tts_engine=tts_engine,
            speak=voice_reply_enabled and voice_allowed,
        )
        st.rerun()

    # Optional Browser Wake-Phrase / Web Speech API Panel
    last_assistant_text = next(
        (m["content"] for m in reversed(history) if m["role"] == "assistant"),
        "",
    )
    if voice_allowed:
        _render_browser_speech_widget(last_assistant_text, allow_wake_word=True)


def _process_query_and_tts(
    *,
    question: str,
    input_mode: str,
    db: DatabaseManager,
    user_context: dict[str, Any],
    session_id: str,
    ai_engine: AIEngine,
    tts_engine: TextToSpeechEngine,
    speak: bool,
) -> None:
    st.session_state["ultron_orb_state"] = "processing"
    st.session_state["ultron_orb_label"] = "PROCESSING QUERY..."
    result = ai_engine.handle_question(
        question=question,
        user_context=user_context,
        session_id=session_id,
        input_mode=input_mode,
    )
    st.session_state["ultron_latest_table"] = result.get("table_records")

    if speak and result.get("answer"):
        audio_bytes, mime, eng = tts_engine.synthesize_speech(result["answer"])
        if audio_bytes:
            st.session_state["ultron_latest_audio"] = (audio_bytes, mime, eng)
            st.session_state["ultron_orb_state"] = "speaking"
            st.session_state["ultron_orb_label"] = f"SPEAKING • {eng.upper()}"
        else:
            st.session_state.pop("ultron_latest_audio", None)
            st.session_state["ultron_orb_state"] = "idle"
            st.session_state["ultron_orb_label"] = "READY • BROWSER TTS FALLBACK"
    else:
        st.session_state.pop("ultron_latest_audio", None)
        st.session_state["ultron_orb_state"] = "idle"
        st.session_state["ultron_orb_label"] = "STANDBY • MICROPHONE INACTIVE"
