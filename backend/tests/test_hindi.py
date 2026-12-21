"""Hindi and Hinglish: language detection, translation around the English search, and the cache.
Run from backend/: python -m pytest"""

import types

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app import main
from app.api import ratelimit
from app.config import get_settings
from app.guardrails.pii import mask_pii
from app.rag import answer_cache, graph, retrieval
from app.rag.language import detect_language, normalize_digits


@pytest.mark.parametrize("text, hint, expected", [
    ("What documents do I need to open an account?", None, "en"),
    ("खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?", None, "hi"),
    ("mujhe account kholne ke liye kya chahiye", None, "hinglish"),
    ("KYC kaise hota hai aur kitna time lagta hai", None, "hinglish"),
    ("Is the account kyc hai?", None, "en"),            # one stray Hindi word is not enough
    ("open account", "hi", "hi"),                        # spoken Hindi is always answered in Hindi
    ("खाता खोलना है", "en", "hi"),                         # the script wins over a hint
    ("", None, "en"),
])
def test_detect_language(text, hint, expected):
    assert detect_language(text, hint) == expected


def test_devanagari_digits_become_ascii_and_are_masked():
    assert normalize_digits("२३४५ ६७८९ ०१२३") == "2345 6789 0123"
    masked = mask_pii("मेरा आधार नंबर २३४५ ६७८९ ०१२३ है")  # Aadhaar numbers never start with 0 or 1
    assert "[AADHAAR]" in masked.text and "0123" not in masked.text and "AADHAAR" in masked.found


# ---- the agent, with search and Groq simulated ----

CHUNK = "Re-KYC is needed at least every 10 years for low-risk customers."


@pytest.fixture
def agent(monkeypatch):
    s = get_settings()
    for name, value in [("self_correction", True), ("grounding_check", True), ("max_regenerations", 1),
                        ("answer_cache_enabled", True), ("stream_answer", True), ("store_interactions", False),
                        ("extra_bank_names", []), ("chat_requests_per_minute_per_ip", 0), ("chat_requests_per_day", 0)]:
        monkeypatch.setattr(s, name, value)
    answer_cache.clear()
    log = types.SimpleNamespace(calls=[], searched=[], prompts=[], answers_checked=[], streamed=0,
                                translate_in="How often do I need to do re-KYC?")

    def fake_search(query, scope=None):
        log.searched.append(query)
        doc = Document(page_content=CHUNK, metadata={"doc_id": "d1", "filename": "rekyc.pdf", "page": 1, "bank": ""})
        return [types.SimpleNamespace(doc=doc, vector_score=0.6)], 0.6

    def fake_json(messages, **_):
        if messages[0]["content"] == graph.GRADE_PROMPT:
            log.calls.append("grade")
            return {"decision": "answer"}
        log.calls.append("check")
        log.answers_checked.append(messages[1]["content"])
        return {"grounded": True, "unsupported": []}

    def fake_complete(messages, **_):
        system = messages[0]["content"]
        if system == graph.TRANSLATE_QUESTION_PROMPT:
            log.calls.append("translate_in")
            return log.translate_in
        if system.startswith("Translate the banking answer"):
            log.calls.append("translate_out")
            target = "Hindi" if "Devanagari" in system else "Hinglish"
            return f"[{target}] " + messages[1]["content"]
        if system == graph.CONTEXTUALIZE_PROMPT:
            log.calls.append("rewrite")
            return "How often do I need to do re-KYC?"
        log.calls.append("generate")
        log.prompts.append(messages[-1]["content"])
        return "Under RBI rules re-KYC is due at least every 10 years for low-risk customers [1]."

    def fake_stream(messages, on_token):
        log.streamed += 1
        on_token("draft")
        return fake_complete(messages)

    monkeypatch.setattr(graph, "search", fake_search)
    monkeypatch.setattr(graph, "scope_for", lambda asked: None)
    monkeypatch.setattr(graph, "banks_with_documents", lambda: [])
    monkeypatch.setattr(graph, "complete_json", fake_json)
    monkeypatch.setattr(graph, "complete", fake_complete)
    monkeypatch.setattr(graph, "complete_stream", fake_stream)
    monkeypatch.setattr(graph, "web_search_available", lambda: False)
    return log


def ask(question, **extra):
    return graph.get_graph().invoke({"question": question, "history": [], **extra})


def test_english_questions_skip_translation_entirely(agent):
    state = ask("How often is re-KYC needed?")
    assert state["lang"] == "en" and "translate_in" not in agent.calls and "translate_out" not in agent.calls
    assert agent.calls == ["grade", "generate", "check"]  # the same steps as before Hindi existed


def test_hindi_question_is_searched_in_english_and_answered_in_hindi(agent):
    state = ask("मुझे re-KYC कितनी बार करना पड़ता है?")
    assert state["lang"] == "hi" and agent.searched == ["How often do I need to do re-KYC?"]
    assert agent.calls == ["translate_in", "grade", "generate", "check", "translate_out"]
    assert state["answer"].startswith("[Hindi] ") and "[1]" in state["answer"]  # citation kept
    assert state["answer_en"].startswith("Under RBI rules")
    assert not agent.answers_checked[0].startswith("[Hindi]")  # the fact-check saw the English answer
    assert agent.streamed == 0  # no English draft is streamed to a Hindi reader


def test_english_users_still_get_a_streamed_draft(agent):
    token = graph.set_token_sink(lambda text: None)
    try:
        ask("How often is re-KYC needed?")
    finally:
        token.var.reset(token)
    assert agent.streamed == 1


def test_hinglish_question_gets_a_hinglish_answer(agent):
    state = ask("mujhe re-KYC kitni baar karna hota hai")
    assert state["lang"] == "hinglish" and state["answer"].startswith("[Hinglish] ")


def test_spoken_hindi_is_answered_in_hindi_even_if_the_transcript_is_roman(agent):
    state = ask("re-KYC how often", lang_hint="hi")
    assert state["lang"] == "hi" and state["answer"].startswith("[Hindi] ")


def test_refusals_are_translated_too(agent, monkeypatch):
    monkeypatch.setattr(graph, "search", lambda q, scope=None: ([], 0.0))
    state = ask("मेरे खाते में कितना बैलेंस है?")
    assert state["outcome"] == "not_found" and state["answer"].startswith("[Hindi] ")
    assert "couldn't find" in state["answer_en"]


# ---- through the API: the cache holds English, and the audit log notes the language ----

@pytest.fixture
def client(agent, monkeypatch):
    monkeypatch.setattr(ratelimit, "_per_ip", ratelimit.defaultdict(ratelimit.deque))
    return TestClient(main.app)


def test_cache_stores_the_english_answer_and_each_user_gets_their_language(client, agent):
    hindi = client.post("/api/chat", json={"question": "मुझे re-KYC कितनी बार करना पड़ता है?"}).json()
    assert hindi["answer"].startswith("[Hindi] ") and not hindi["cached"]
    english = client.post("/api/chat", json={"question": "How often do I need to do re-KYC?"}).json()
    assert english["cached"] and english["answer"].startswith("Under RBI rules")  # English, from the cache
    hindi_again = client.post("/api/chat", json={"question": "मुझे re-KYC कितनी बार करना पड़ता है?"}).json()
    assert hindi_again["cached"] and hindi_again["answer"].startswith("[Hindi] Under RBI rules")


def test_web_answers_get_a_label_in_the_users_language(client, agent, monkeypatch):
    monkeypatch.setattr(graph, "web_search_available", lambda: True)
    monkeypatch.setattr(graph, "web_search", lambda q: [types.SimpleNamespace(title="RBI", url="https://rbi.org.in/x", content="c")])
    monkeypatch.setattr(graph, "complete_json", lambda m, **k: {"decision": "not_in_documents"} if m[0]["content"] == graph.GRADE_PROMPT
                        else {"grounded": True, "unsupported": []})
    res = client.post("/api/chat", json={"question": "मुझे re-KYC कितनी बार करना पड़ता है?"}).json()
    assert res["outcome"] == "answered_web" and res["answer"].startswith("🌐 *यह जानकारी आधिकारिक वेबसाइटों से मिली है")


def test_voice_requests_are_tagged_and_carry_the_spoken_language(client, agent):
    res = client.post("/api/chat", json={"question": "re-KYC how often", "input_mode": "voice", "language": "hi"}).json()
    assert res["answer"].startswith("[Hindi] ")
    bad = client.post("/api/chat", json={"question": "x", "language": "fr"})
    assert bad.status_code == 422


@pytest.mark.parametrize("answer", [
    "I'm not sure what you'd like to know. Could you please clarify your question?",
    "Please rephrase your question.",
    "I couldn't find that in the pages.",
])
def test_clarifying_replies_after_a_web_search_are_refusals_not_labelled_answers(answer):
    assert graph._NOT_FOUND.search(answer)
