"""Text-to-Speech synthesis engine using Gemini 3.8 Flash TTS with gTTS fallback."""

from __future__ import annotations

import base64
import io
import re
from typing import Optional

from google import genai
from gtts import gTTS

import config


def prepare_text_for_speech(text: str, max_chars: int = 750) -> str:
    """Clean markdown formatting into natural, bounded spoken prose."""
    cleaned = str(text or "")
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"^\s*[-*•]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"\s*\n+\s*", ". ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()

    if len(cleaned) > max_chars:
        # Avoid reading huge multi-row tables verbatim over audio
        cut = cleaned[:max_chars].rsplit(".", 1)[0].strip()
        if cut:
            cleaned = f"{cut}. Full details are displayed on your screen."
        else:
            cleaned = cleaned[:max_chars].strip() + "... Full details are displayed on your screen."
    return cleaned


class TextToSpeechEngine:
    """Generates spoken WAV/MP3 responses for ULTRON."""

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

    def synthesize_speech(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
    ) -> tuple[Optional[bytes], str, str]:
        """Return (audio_bytes, mime_type, engine_used). Returns (None, '', 'browser') if server TTS unavailable."""
        spoken_text = prepare_text_for_speech(text)
        if not spoken_text:
            return None, "", "none"

        # 1. Primary: Gemini 3.8 Flash TTS
        client = self._get_client()
        if client:
            try:
                response = client.interactions.create(
                    model=config.GEMINI_TTS_MODEL,
                    input=[
                        {
                            "type": "text",
                            "text": spoken_text,
                            "annotations": [
                                {
                                    "type": "speech_metadata",
                                    "style": "clear, calm, futuristic AI assistant, professional",
                                }
                            ],
                        }
                    ],
                    response_format={"type": "audio"},
                    generation_config={
                        "speech_config": [{"voice": voice or config.GEMINI_TTS_VOICE}]
                    },
                    store=False,
                )
                if response.output_audio and response.output_audio.data:
                    audio_bytes = base64.b64decode(response.output_audio.data)
                    mime = response.output_audio.mime_type or "audio/wav"
                    return audio_bytes, mime, "gemini-3.8-flash-tts"
            except Exception:
                pass

        # 2. Fallback: gTTS (MP3)
        try:
            buf = io.BytesIO()
            tts = gTTS(text=spoken_text, lang="en", slow=False)
            tts.write_to_fp(buf)
            buf.seek(0)
            return buf.read(), "audio/mp3", "gtts"
        except Exception:
            return None, "", "browser_fallback"
