"""The speech-to-text endpoint behind the microphone button, with Groq simulated.
Run from backend/: python -m pytest"""

import types

import groq
import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import ratelimit, voice
from app.config import get_settings

AUDIO = b"\x1aE\xdf\xa3" + b"\x00" * 4000  # a few KB that look like a recording to the size checks


def _error(cls, status):
    return cls("x", response=httpx.Response(status, request=httpx.Request("POST", "https://x")), body=None)


@pytest.fixture
def whisper(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "voice_enabled", True)
    monkeypatch.setattr(s, "voice_max_audio_kb", 64)
    monkeypatch.setattr(s, "voice_requests_per_minute_per_ip", 100)
    monkeypatch.setattr(s, "whisper_model", "whisper-large-v3-turbo")
    monkeypatch.setattr(ratelimit, "_per_ip", ratelimit.defaultdict(ratelimit.deque))
    state = types.SimpleNamespace(calls=[], replies=[types.SimpleNamespace(text="How often is re-KYC needed?",
                                                                           language="english")], error=None)

    def create(**kwargs):
        state.calls.append(kwargs)
        if state.error:
            raise state.error
        return state.replies.pop(0) if len(state.replies) > 1 else state.replies[0]

    client = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=types.SimpleNamespace(create=create)))
    monkeypatch.setattr(voice, "get_client", lambda: client)
    return state


@pytest.fixture
def http():
    return TestClient(main.app)


def post(http, data=AUDIO, content_type="audio/webm;codecs=opus", language=""):
    return http.post("/api/voice/transcribe", files={"audio": ("rec", data, content_type)}, data={"language": language})


def test_english_recording_is_transcribed(http, whisper):
    r = post(http)
    assert r.status_code == 200 and r.json() == {"text": "How often is re-KYC needed?", "language": "en"}
    call = whisper.calls[0]
    assert call["model"] == "whisper-large-v3-turbo" and call["file"][0] == "question.webm"
    assert call["response_format"] == "verbose_json" and "language" not in call  # auto-detect


def test_hindi_is_detected(http, whisper):
    whisper.replies = [types.SimpleNamespace(text="रीकेवाईसी कितनी बार करना होता है?", language="hindi")]
    assert post(http).json()["language"] == "hi"


def test_a_language_choice_is_passed_on_and_wins(http, whisper):
    whisper.replies = [types.SimpleNamespace(text="re-KYC kitni baar", language="english")]
    r = post(http, language="hi")
    assert r.json()["language"] == "hi" and whisper.calls[0]["language"] == "hi"


def test_hindi_heard_as_urdu_is_asked_again_as_hindi(http, whisper):
    whisper.replies = [types.SimpleNamespace(text="ری کے وائی سی", language="urdu"),
                       types.SimpleNamespace(text="रीकेवाईसी कितनी बार?", language="hindi")]
    r = post(http)
    assert r.json() == {"text": "रीकेवाईसी कितनी बार?", "language": "hi"}
    assert len(whisper.calls) == 2 and whisper.calls[1]["language"] == "hi"


def test_other_languages_are_declined_politely(http, whisper):
    whisper.replies = [types.SimpleNamespace(text="Bonjour", language="french")]
    r = post(http)
    assert r.status_code == 422 and "English and Hindi" in r.json()["detail"]


@pytest.mark.parametrize("reply, status", [
    (types.SimpleNamespace(text="   ", language="english"), 422),
])
def test_silence_is_rejected(http, whisper, reply, status):
    whisper.replies = [reply]
    r = post(http)
    assert r.status_code == status and "couldn't hear" in r.json()["detail"]


def test_size_and_format_checks_happen_before_groq_is_called(http, whisper):
    assert post(http, data=b"x" * 100).status_code == 422                # too short
    assert post(http, data=AUDIO * 20).status_code == 413                # over VOICE_MAX_AUDIO_KB
    assert post(http, content_type="text/plain").status_code == 415      # not audio
    assert whisper.calls == []


def test_can_be_turned_off(http, whisper, monkeypatch):
    monkeypatch.setattr(get_settings(), "voice_enabled", False)
    assert post(http).status_code == 404 and whisper.calls == []


@pytest.mark.parametrize("error, status", [
    (_error(groq.AuthenticationError, 401), 503),
    (_error(groq.RateLimitError, 429), 503),
    (_error(groq.BadRequestError, 400), 422),
    (RuntimeError("boom"), 502),
])
def test_groq_problems_become_clear_messages(http, whisper, error, status):
    whisper.error = error
    r = post(http)
    assert r.status_code == status and r.json()["detail"]


def test_voice_has_its_own_per_minute_limit(http, whisper, monkeypatch):
    monkeypatch.setattr(get_settings(), "voice_requests_per_minute_per_ip", 2)
    assert [post(http).status_code for _ in range(3)] == [200, 200, 429]


def test_the_words_are_never_logged(http, whisper, caplog):
    with caplog.at_level("INFO"):
        assert post(http).status_code == 200
    record = next(r for r in caplog.records if getattr(r, "fields", {}).get("event") == "voice_transcribed")
    assert set(record.fields) == {"event", "audio_kb", "language", "chars", "duration_ms"}
    assert "re-KYC" not in caplog.text


def test_whisper_is_told_the_bank_names_to_expect(http, whisper):
    post(http)
    assert "SBI" in whisper.calls[0]["prompt"] and "KYC" in whisper.calls[0]["prompt"]


LONG_ANSWER = "Video KYC needs your Aadhaar, PAN and a live selfie. " * 8


def summary(http, text):
    return http.post("/api/voice/summary", json={"text": text})


def test_short_answers_are_read_as_they_are_without_an_ai_call(http, whisper, monkeypatch):
    monkeypatch.setattr(voice, "complete", lambda *a, **k: pytest.fail("no AI call for a short answer"))
    r = summary(http, "Keep your PAN ready.")
    assert r.status_code == 200 and r.json() == {"text": "Keep your PAN ready.", "shortened": False}


def test_long_answers_get_a_short_spoken_version(http, whisper, monkeypatch):
    seen = {}

    def fake(messages, json_mode=False, fast=False):
        seen["fast"], seen["prompt"], seen["user"] = fast, messages[0]["content"], messages[1]["content"]
        return "You need Aadhaar, PAN and a selfie."

    monkeypatch.setattr(voice, "complete", fake)
    r = summary(http, LONG_ANSWER)
    assert r.json() == {"text": "You need Aadhaar, PAN and a selfie.", "shortened": True}
    assert seen["fast"] and "45 words" in seen["prompt"] and "<answer>" in seen["user"]


def test_summary_falls_back_to_the_full_answer_if_the_ai_fails(http, whisper, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(voice, "complete", boom)
    r = summary(http, LONG_ANSWER)
    assert r.status_code == 200 and r.json()["shortened"] is False and r.json()["text"] == LONG_ANSWER.strip()


def test_summary_is_rate_limited_like_transcription(http, whisper, monkeypatch):
    monkeypatch.setattr(get_settings(), "voice_requests_per_minute_per_ip", 1)
    assert summary(http, "Hello.").status_code == 200
    assert summary(http, "Hello.").status_code == 429
