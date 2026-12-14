"""Speech-to-Text engine using Gemini Audio Transcription with SpeechRecognition fallback."""

from __future__ import annotations

import base64
import io
import re
from typing import Optional

import speech_recognition as sr
from google import genai

import config


class SpeechToTextEngine:
    """Transcribes recorded WAV/audio bytes into clean text for ULTRON."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = (api_key if api_key is not None else config.GEMINI_API_KEY).strip()
        self._client: Optional[genai.Client] = None

    def _get_client(self) -> Optional[genai.Client]:
        if not self.api_key:
            return None
        if self._client is None:
            self._client = genai.Client(
                api_key=self.api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
    ) -> tuple[bool, str, str]:
        """Return (success, transcript_or_error, engine_used)."""
        if not audio_bytes or len(audio_bytes) < 64:
            return False, "No audio data was captured. Please record your voice and try again.", "none"

        # 1. Primary: Gemini 3.5 Transcribe
        client = self._get_client()
        if client:
            try:
                audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")
                interaction = client.interactions.create(
                    model=config.GEMINI_STT_MODEL,
                    input=[
                        {
                            "type": "audio",
                            "data": audio_b64,
                            "mime_type": mime_type,
                        }
                    ],
                    generation_config={
                        "transcription_config": {
                            "custom_vocabulary": [
                                "ULTRON",
                                "Hey ULTRON",
                                "Reg no",
                                "register number",
                                "course name",
                                "71052508",
                                "B.tech AI and DS",
                                "AIDS",
                                "Generative AI",
                                "Coimbatore Institute of Engineering and Technology",
                            ],
                            "mode": {"type": "smart"},
                        }
                    },
                    store=False,
                )
                transcript = (interaction.output_text or "").strip()
                if transcript:
                    return True, transcript, "gemini-3.5-transcribe"
            except Exception:
                pass

        # 2. Fallback: SpeechRecognition (Google Web Speech via WAV BytesIO)
        try:
            recognizer = sr.Recognizer()
            with sr.AudioFile(io.BytesIO(audio_bytes)) as source:
                audio_data = recognizer.record(source)
            transcript = recognizer.recognize_google(audio_data)
            transcript = (transcript or "").strip()
            if transcript:
                return True, transcript, "speech_recognition"
        except sr.UnknownValueError:
            return False, "Could not understand the audio clearly. Please speak closer to your microphone or type your question.", "speech_recognition"
        except Exception as exc:
            return False, f"Voice transcription failed ({exc}). Please type your question instead.", "error"

        return False, "No speech detected in the recording.", "none"

    @staticmethod
    def contains_wake_phrase(text: str) -> bool:
        return bool(re.search(r"\b(?:hey|hi|ok)?\s*ultron\b", text or "", re.IGNORECASE))
