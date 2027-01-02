"""Shared on-demand cached Gemini native TTS client for Memory and Language Lab."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import tempfile
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

GEMINI_TTS_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"

DIALECT_LABELS: dict[str, str] = {
    "es-MX": "Mexican / neutral Latin American Spanish",
    "es-ES": "Spain (Castilian) Spanish",
    "es-419": "Latin American Spanish",
    "ca": "Catalan",
    "fr-FR": "Metropolitan French (Paris)",
    "ja-JP": "Standard Tokyo Japanese",
    "it-IT": "Standard Italian",
    "de-DE": "Standard German",
    "pt-BR": "Brazilian Portuguese",
    "en-US": "American English",
    "en-GB": "British English",
    "zh-CN": "Mandarin Chinese",
    "ko-KR": "Standard Korean",
}

VOICE_BY_DIALECT: dict[str, str] = {
    "es-ES": "Kore",
    "es-MX": "Aoede",
    "es-419": "Aoede",
    "ca": "Leda",
    "fr-FR": "Aoede",
    "ja-JP": "Kore",
    "it-IT": "Aoede",
    "de-DE": "Kore",
    "pt-BR": "Aoede",
    "en-US": "Aoede",
    "en-GB": "Kore",
    "zh-CN": "Kore",
    "ko-KR": "Aoede",
}


class TTSError(Exception):
    """Raised when Gemini TTS synthesis fails or is unconfigured."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def dialect_label(code: str) -> str:
    clean = (code or "").strip()
    return DIALECT_LABELS.get(clean, clean or "natural speech")


def wrap_pcm_as_wav(
    pcm_bytes: bytes,
    *,
    sample_rate: int = 24000,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    """Wrap raw linear PCM bytes in a RIFF/WAV header if not already WAV-encoded."""
    if pcm_bytes[:4] == b"RIFF":
        return pcm_bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _extract_usage(resp_json: dict[str, Any]) -> dict[str, int]:
    meta = resp_json.get("usageMetadata") or {}
    return {
        "input_tokens": int(meta.get("promptTokenCount") or 0),
        "output_tokens": int(meta.get("candidatesTokenCount") or 0)
        + int(meta.get("thoughtsTokenCount") or 0),
        "cached_tokens": int(meta.get("cachedContentTokenCount") or 0),
    }


class GeminiTTSClient:
    """On-demand file-cached native TTS using Gemini Flash TTS models."""

    VOICE_BY_DIALECT: dict[str, str] = VOICE_BY_DIALECT

    def __init__(
        self,
        *,
        api_key: str | Callable[[], str],
        cache_dir_fn: Callable[[str], Path],
        tts_model: str = DEFAULT_TTS_MODEL,
        timeout_seconds: float = 35.0,
    ) -> None:
        self._api_key = api_key
        self._cache_dir_fn = cache_dir_fn
        self.tts_model = (tts_model or DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL
        self.timeout_seconds = float(timeout_seconds)
        self._local = threading.local()

    def _resolve_api_key(self) -> str:
        raw = self._api_key() if callable(self._api_key) else self._api_key
        return str(raw or "").strip()

    def _get_session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._local.session = sess
        return sess

    def cache_path(self, user_id: str, text: str, voice_dialect: str, speed: str) -> Path:
        key = hashlib.sha256(
            f"{self.tts_model}|{voice_dialect}|{speed}|{text.strip()}".encode()
        ).hexdigest()[:24]
        return Path(self._cache_dir_fn(user_id)) / f"{key}.wav"

    def synthesize_or_get_cached(
        self,
        *,
        user_id: str,
        text: str,
        voice_dialect: str = "es-MX",
        speed: str = "normal",
    ) -> tuple[Path, bool, dict[str, int]]:
        clean_text = (text or "").strip()[:450]
        if not clean_text:
            raise TTSError("Nothing to speak for this item.", status_code=400)
        clean_dialect = (voice_dialect or "en-US").strip()[:24] or "en-US"
        clean_speed = "slow" if speed == "slow" else "normal"
        target_path = self.cache_path(user_id, clean_text, clean_dialect, clean_speed)
        if target_path.is_file() and target_path.stat().st_size > 100:
            return target_path, True, {}

        api_key = self._resolve_api_key()
        if not api_key:
            raise TTSError("Native TTS requires GEMINI_API_KEY.", status_code=503)

        d_label = dialect_label(clean_dialect)
        pace_desc = (
            "slow, clear, learner-friendly articulation with clean syllables"
            if clean_speed == "slow"
            else "natural everyday conversational native speed"
        )
        voice_name = self.VOICE_BY_DIALECT.get(clean_dialect, "Aoede")
        prompt = (
            f"Read ONLY the exact text below aloud in {d_label} at {pace_desc}. "
            "Do not add any commentary, translation, or extra words.\n\n"
            f"{clean_text}"
        )

        url = f"{GEMINI_TTS_API_BASE}/{self.tts_model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice_name},
                    }
                },
            },
        }
        try:
            resp = self._get_session().post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise TTSError(f"Could not reach Gemini TTS API: {exc}", status_code=502) from exc

        if resp.status_code >= 400:
            raise TTSError(
                f"Gemini TTS error ({resp.status_code}): {resp.text[:220].strip()}",
                status_code=502,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        audio_b64 = ""
        mime = ""
        for cand in candidates:
            for part in ((cand or {}).get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    audio_b64 = str(inline["data"])
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
                    break
            if audio_b64:
                break

        if not audio_b64:
            raise TTSError("TTS model did not return audio data.", status_code=502)

        raw = base64.b64decode(audio_b64)
        sample_rate = 24000
        m = re.search(r"rate=(\d+)", mime)
        if m:
            sample_rate = max(8000, min(48000, int(m.group(1))))
        wav_bytes = wrap_pcm_as_wav(raw, sample_rate=sample_rate)

        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                dir=str(target_path.parent),
                prefix=f".{target_path.stem}-",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_name = tmp_file.name
                tmp_file.write(wav_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_name, target_path)
        except Exception:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            raise
        return target_path, False, _extract_usage(data)
