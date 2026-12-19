"""Speech to text for the microphone button.

The browser records a short question, this endpoint sends it to Groq's Whisper model and returns the
text, and the chat page then asks that text like any typed question (masking, search, checks).

Audio is read into memory, sent to Groq and dropped: it is never written to disk or stored. Only the
size, the language and the length of the text are logged, never the words.
"""

import logging
import time
from typing import Literal

import groq
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from app.api import ratelimit
from app.config import get_settings
from app.observability import log_event
from app.rag.graph import LLMNotConfiguredError, get_client
from app.rag.language import detect_language

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice"])

# Audio types browsers record, and the file extension Groq needs to recognise the format.
_EXTENSIONS = {
    "audio/webm": "webm", "video/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4", "audio/x-m4a": "m4a",
    "audio/m4a": "m4a", "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
    "audio/wave": "wav", "audio/flac": "flac",
}
_MIN_BYTES = 1024  # anything smaller is a tap, not a question
_MAX_TEXT = 2000  # the same limit as a typed question


class Transcript(BaseModel):
    text: str
    language: Literal["en", "hi"]  # what was heard; Hindi questions are answered in Hindi


def limit_voice(request: Request) -> None:
    """Per-visitor per-minute limit on recordings. Transcribing costs a little, so it has its own limit;
    the daily question cap is applied when the transcript is asked as a question."""
    client = f"voice:{ratelimit._client_ip(request)}"
    ratelimit.check_limits(client, get_settings().voice_requests_per_minute_per_ip, count_daily=False)


def _call_whisper(data: bytes, filename: str, language: str | None):
    kwargs = {"file": (filename, data), "model": get_settings().whisper_model,
              "response_format": "verbose_json", "temperature": 0.0}
    if language:
        kwargs["language"] = language  # forcing the language avoids Hindi being heard as Urdu
    return get_client().audio.transcriptions.create(**kwargs)


@router.post("/transcribe", response_model=Transcript, dependencies=[Depends(limit_voice)])
def transcribe(audio: UploadFile = File(...), language: str = Form("", max_length=8)) -> Transcript:
    """Turn a recording (up to VOICE_MAX_AUDIO_KB) into text. language: "en", "hi" or empty to detect."""
    settings = get_settings()
    if not settings.voice_enabled:
        raise HTTPException(404, "Voice questions are not enabled on this server.")
    hint = language if language in ("en", "hi") else None

    content_type = (audio.content_type or "").split(";")[0].strip().lower()
    extension = _EXTENSIONS.get(content_type)
    if extension is None:
        raise HTTPException(415, "This audio format is not supported. Please try another browser.")
    max_bytes = settings.voice_max_audio_kb * 1024
    data = audio.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, "The recording is too long. Please ask in under 30 seconds.")
    if len(data) < _MIN_BYTES:
        raise HTTPException(422, "The recording was too short. Hold on a little longer and try again.")

    started = time.perf_counter()
    try:
        result = _call_whisper(data, f"question.{extension}", hint)
        heard = (getattr(result, "language", "") or "").lower()
        if hint is None and heard == "urdu":  # spoken Hindi is sometimes heard as Urdu: ask again as Hindi
            hint = "hi"
            result = _call_whisper(data, f"question.{extension}", "hi")
            heard = "hindi"
    except LLMNotConfiguredError as exc:
        raise HTTPException(503, str(exc))
    except groq.AuthenticationError:
        logger.error("Groq rejected the API key (401) while transcribing.")
        raise HTTPException(503, "The speech service rejected the API key. Check GROQ_API_KEY on the server.")
    except groq.RateLimitError:
        logger.warning("Groq rate limit reached while transcribing")
        raise HTTPException(503, "The speech service is busy right now. Please try again in a minute.")
    except groq.BadRequestError:
        raise HTTPException(422, "I couldn't read that recording. Please try again.")
    except Exception:
        logger.exception("Transcription failed")
        raise HTTPException(502, "I couldn't turn your speech into text. Please try again or type your question.")

    text = (getattr(result, "text", "") or "").strip()[:_MAX_TEXT]
    if not text:
        raise HTTPException(422, "I couldn't hear anything. Please try again, a little closer to the microphone.")

    if hint:
        lang = hint
    elif heard == "english":
        lang = "en"
    elif heard == "hindi" or detect_language(text) == "hi":
        lang = "hi"
    elif heard:
        raise HTTPException(422, "I understand English and Hindi. Please ask in one of those.")
    else:
        lang = "en"
    log_event(logger, "voice_transcribed", audio_kb=round(len(data) / 1024), language=lang, chars=len(text),
              duration_ms=round((time.perf_counter() - started) * 1000))
    return Transcript(text=text, language=lang)
