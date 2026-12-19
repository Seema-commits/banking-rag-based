"""Tests for small-talk detection. Run from backend/: python -m pytest"""

import json
from pathlib import Path

import pytest

from app.config import get_settings
from app.rag import registry, smalltalk
from app.rag.registry import DocumentRecord
from app.rag.smalltalk import small_talk_reply


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Hi", "greeting"), ("hello!", "greeting"), ("Hey there", "greeting"), ("hiii", "greeting"),
        ("Good morning", "greeting"), ("Namaste 🙏", "greeting"), ("hi, how are you?", "greeting"),
        ("Thanks", "thanks"), ("thank you so much!", "thanks"), ("ok thanks", "thanks"), ("thx", "thanks"),
        ("Bye", "goodbye"), ("ok bye", "goodbye"), ("see you later", "goodbye"),
        ("What can you do?", "help"), ("help", "help"), ("How can you help me?", "help"),
    ],
)
def test_detects_small_talk(text, kind):
    result = small_talk_reply(text)
    assert result is not None and result[0] == kind and result[1]


@pytest.mark.parametrize(
    "text",
    [
        "What we need in KYC in delhi",
        "hi, what documents do I need for KYC?",
        "Thanks, and what is the minimum balance?",
        "help me close my account",
        "Hello, can I do video KYC on Sunday?",
        "",
    ],
)
def test_real_questions_are_not_small_talk(text):
    assert small_talk_reply(text) is None


def test_no_eval_question_is_small_talk():
    path = Path(__file__).resolve().parents[2] / "eval" / "questions.jsonl"
    questions = [json.loads(line)["question"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [q for q in questions if small_talk_reply(q)] == []


@pytest.fixture
def banks(monkeypatch):
    held: list[str] = []
    monkeypatch.setattr(get_settings(), "assistant_name", "Indian Banking Guide")
    monkeypatch.setattr(registry, "list_documents", lambda: [
        DocumentRecord(id=str(i), filename=f"{i}.pdf", pages=1, chunks=1, uploaded_at="x", bank=b)
        for i, b in enumerate(["", *held])])
    return held


@pytest.mark.parametrize("text", [
    "who are you", "Which bank are you?", "what is your name", "are you a bank", "bank name", "which bank is this?",
])
def test_identity_questions_get_the_assistants_name_and_say_it_is_not_a_bank(text, banks):
    kind, reply = small_talk_reply(text)
    assert kind == "identity"
    assert "Indian Banking Guide" in reply and "not a bank" in reply
    assert "I don't have any bank-specific documents yet" in reply


def test_reply_lists_the_banks_that_have_documents(banks):
    banks.extend(["State Bank of India", "HDFC Bank"])
    _, reply = small_talk_reply("What can you do?")
    assert "documents specific to HDFC Bank and State Bank of India" in reply
    assert "any other bank I can share the general rules" in reply


@pytest.mark.parametrize("text, kind", [
    ("नमस्ते", "greeting"), ("धन्यवाद", "thanks"), ("शुक्रिया!", "thanks"), ("अलविदा", "goodbye"),
    ("आप कौन हैं", "identity"), ("आपका नाम क्या है?", "identity"), ("आप क्या कर सकते हैं", "help"),
])
def test_hindi_small_talk_gets_a_hindi_reply(text, kind, banks):
    result = small_talk_reply(text)
    assert result is not None and result[0] == kind
    assert any("\u0900" <= c <= "\u097f" for c in result[1])  # written in Devanagari


@pytest.mark.parametrize("text, kind", [
    ("namaste", "greeting"), ("dhanyavad", "thanks"), ("shukriya", "thanks"), ("aap kaun hain", "identity"),
    ("kaun sa bank", "identity"), ("aap kya kar sakte hain", "help"),
])
def test_hinglish_small_talk_gets_a_hinglish_reply(text, kind, banks):
    result = small_talk_reply(text)
    assert result is not None and result[0] == kind
    assert not any("\u0900" <= c <= "\u097f" for c in result[1])  # Hindi in English letters
    assert any(w in result[1].lower() for w in ("main ", "aapka", "alvida", "mere", "namaste"))


def test_hindi_vowel_signs_survive_normalisation():
    assert smalltalk._normalize("नमस्ते!!") == "नमस्ते"
