"""Questions that name a bank. Run from backend/: python -m pytest

The assistant is a general banking guide. Documents can carry a bank tag; a question that names a
bank is answered from that bank's documents plus the general ones, with citations, and a bank with
no documents gets a plain "I don't have specific information about it" plus the general rules.
"""

import types

import pytest
from langchain_core.documents import Document

from app.config import get_settings
from app.rag import graph, retrieval
from app.rag.banks import canonical_bank, find_banks, join_names
from app.rag.registry import DocumentRecord


@pytest.mark.parametrize("text, banks", [
    ("I want to open my kids account in HDFC Bank. Is there any minimum balance?", ["HDFC Bank"]),
    ("minimum balance at hdfc for a 14 year old", ["HDFC Bank"]),
    ("Does SBI allow video KYC?", ["State Bank of India"]),
    ("Is the State Bank of India charge the same?", ["State Bank of India"]),
    ("Compare HDFC and SBI savings charges", ["HDFC Bank", "State Bank of India"]),
    ("Union Bank of India vs Bank of India", ["Union Bank of India", "Bank of India"]),
    ("compare with Kotak", ["Kotak Mahindra Bank"]),
    ("What about South Indian Bank?", ["South Indian Bank"]),
])
def test_finds_banks_in_order(text, banks):
    assert find_banks(text) == banks


@pytest.mark.parametrize("text", [
    "What documents do I need to open a savings account?",
    "What does the Reserve Bank of India say about KYC updation?",
    "Is the Reserve Bank's rule on re-KYC the same for minors?",
    "Is my sbin0001 IFSC wrong?",  # 'sbi' inside another word isn't a match
    "",
])
def test_ignores_rbi_and_plain_questions(text):
    assert find_banks(text) == []


def test_extra_names_and_canonical_tags():
    assert find_banks("What does Acme Co-op charge?", ["Acme Co-op"]) == ["Acme Co-op"]
    assert canonical_bank("sbi") == "State Bank of India"
    assert canonical_bank("  HDFC  ") == "HDFC Bank"
    assert canonical_bank("") == ""
    assert canonical_bank("acme co-op") == "Acme Co-Op"
    assert join_names(["A"]) == "A" and join_names(["A", "B", "C"]) == "A, B and C"


# ---- which documents a question may search ----

def _docs(*banks):
    return [DocumentRecord(id=str(i), filename=f"{i}.pdf", pages=1, chunks=1, uploaded_at="x", bank=b)
            for i, b in enumerate(banks)]


@pytest.mark.parametrize("banks_in_registry, asked, expected", [
    (("", ""), ["State Bank of India"], None),                    # nothing is bank-specific: search everything
    (("", "State Bank of India"), [], {""}),                       # no bank named: general guidance only
    (("", "State Bank of India"), ["State Bank of India"], {"State Bank of India", ""}),
    (("", "State Bank of India"), ["HDFC Bank"], {""}),            # a bank we have nothing for: general only
    (("", "State Bank of India"), ["HDFC Bank", "State Bank of India"], {"State Bank of India", ""}),
    (("State Bank of India",), [], None),                          # no general documents exist: don't hide everything
])
def test_scope_for(monkeypatch, banks_in_registry, asked, expected):
    monkeypatch.setattr(retrieval.registry, "list_documents", lambda: _docs(*banks_in_registry))
    assert retrieval.scope_for(asked) == expected


def test_bm25_respects_the_bank_scope():
    docs = [Document(page_content="minimum balance charges", metadata={"bank": ""}),
            Document(page_content="minimum balance charges sbi", metadata={"bank": "State Bank of India"})]
    index = retrieval.BM25Index(["a", "b"], docs)
    assert {i for i, _ in index.search("minimum balance", 5)} == {0, 1}
    assert [i for i, _ in index.search("minimum balance", 5, {"State Bank of India"})] == [1]
    assert [i for i, _ in index.search("minimum balance", 5, {""})] == [0]


# ---- the agent, with search and Groq simulated ----

GENERAL = ("Banks in India must complete KYC under the RBI Master Direction. Re-KYC is needed at least every "
           "10 years for low-risk customers.")


@pytest.fixture
def agent(monkeypatch):
    settings = get_settings()
    for name, value in [("assistant_name", "Indian Banking Guide"), ("extra_bank_names", []),
                        ("self_correction", True), ("grounding_check", True), ("max_regenerations", 1),
                        ("max_query_rewrites", 1), ("answer_cache_enabled", False), ("stream_answer", False)]:
        monkeypatch.setattr(settings, name, value)

    log = types.SimpleNamespace(calls=[], prompts=[], scopes=[], web=0, grade="answer", grounded=[True],
                                found=True, tagged=[], sources_meta={"bank": "", "doc_date": ""})

    def fake_search(query, scope=None):
        log.calls.append("search")
        log.scopes.append(scope)
        if not log.found:
            return [], 0.0
        doc = Document(page_content=GENERAL, metadata={"doc_id": "d1", "filename": "kyc-guide.pdf", "page": 3,
                                                       **log.sources_meta})
        return [types.SimpleNamespace(doc=doc, vector_score=0.6)], 0.6

    def fake_json(messages, **_):
        if messages[0]["content"] == graph.GRADE_PROMPT:
            log.calls.append("grade")
            return {"decision": log.grade}
        log.calls.append("check")
        ok = log.grounded.pop(0) if log.grounded else False
        return {"grounded": ok, "unsupported": [] if ok else ["a claim that is not in the sources"]}

    def fake_complete(messages, **_):
        if messages[0]["content"] == graph.CONTEXTUALIZE_PROMPT:
            log.calls.append("rewrite")
            return "Minimum balance for a 14 year old's account at HDFC Bank"
        if messages[0]["content"] == graph.SEARCH_REWRITE_PROMPT:
            log.calls.append("query_rewrite")
            return "reworded"
        log.calls.append("generate")
        log.prompts.append(messages[0]["content"])
        return "Under RBI rules re-KYC is due at least every 10 years for low-risk customers [1]."

    def fake_web(query):
        log.web += 1
        return []

    monkeypatch.setattr(graph, "search", fake_search)
    monkeypatch.setattr(graph, "scope_for", lambda asked: retrieval.scope_for(asked))
    monkeypatch.setattr(retrieval.registry, "list_documents", lambda: _docs("", *log.tagged))
    monkeypatch.setattr(graph, "banks_with_documents", lambda: sorted(set(log.tagged)))
    monkeypatch.setattr(graph, "complete_json", fake_json)
    monkeypatch.setattr(graph, "complete", fake_complete)
    monkeypatch.setattr(graph, "web_search", fake_web)
    monkeypatch.setattr(graph, "web_search_available", lambda: True)
    return log


def ask(question, history=None):
    return graph.get_graph().invoke({"question": question, "history": history or []})


def test_bank_without_documents_gets_a_plain_note_and_the_general_rules(agent):
    state = ask("How often do I need to do re-KYC at HDFC Bank?")
    assert state["outcome"] == "answered" and state["banks_missing"] == ["HDFC Bank"]
    assert agent.calls == ["search", "grade", "generate", "check"]  # one pass, no web, no retries
    prompt = agent.prompts[0]
    assert "You have no documents specific to HDFC Bank" in prompt
    assert "Never state or guess anything specific about HDFC Bank" in prompt
    assert "The customer asks about" not in prompt


def test_not_in_documents_for_such_a_bank_refuses_fast_with_a_clear_message(agent):
    agent.grade = "not_in_documents"
    state = ask("What is HDFC Bank's minimum balance?")
    assert state["outcome"] == "other_bank"
    assert agent.calls == ["search", "grade"] and agent.web == 0
    assert "I don't have specific information about HDFC Bank" in state["answer"]
    assert "general guidance that applies to all banks" in state["answer"]


def test_nothing_retrieved_names_the_bank(agent):
    agent.found = False
    state = ask("Does ICICI have a kids account?")
    assert state["outcome"] == "other_bank" and "ICICI Bank" in state["answer"]
    assert agent.calls == ["search"]


def test_failed_fact_check_names_the_bank_instead_of_couldnt_verify(agent):
    agent.grounded = [False, False]
    state = ask("Re-KYC at HDFC?")
    assert state["outcome"] == "other_bank" and "couldn't verify" not in state["answer"] and agent.web == 0


def test_bank_with_documents_searches_its_documents_and_is_cited(agent):
    agent.tagged = ["State Bank of India"]
    agent.sources_meta = {"bank": "State Bank of India", "doc_date": "2026-10"}
    state = ask("What is the re-KYC rule at SBI?")
    assert state["outcome"] == "answered" and state["banks_missing"] == []
    assert agent.scopes == [{"State Bank of India", ""}]  # that bank's documents plus the general ones
    prompt = agent.prompts[0]
    assert "The customer asks about State Bank of India" in prompt and "no documents specific" not in prompt
    assert "(source: kyc-guide.pdf, page 3, bank: State Bank of India, dated 2026-10)" in prompt
    group = state["sources"][0]
    assert group["bank"] == "State Bank of India" and group["doc_date"] == "2026-10"


def test_two_banks_one_covered_one_not(agent):
    agent.tagged = ["State Bank of India"]
    state = ask("Compare re-KYC at SBI and HDFC")
    assert state["banks_missing"] == ["HDFC Bank"]
    prompt = agent.prompts[0]
    assert "The customer asks about State Bank of India" in prompt
    assert "You have no documents specific to HDFC Bank" in prompt


def test_no_bank_named_uses_general_documents_only_when_banks_are_tagged(agent):
    agent.tagged = ["State Bank of India"]
    ask("How often is re-KYC needed?")
    assert agent.scopes == [{""}]


def test_no_bank_documents_at_all_searches_everything(agent):
    ask("How often is re-KYC needed?")
    assert agent.scopes == [None]


def test_a_bank_an_admin_tagged_is_recognised_even_if_not_in_the_built_in_list(agent):
    agent.tagged = ["Acme Co-Op"]
    state = ask("What does Acme Co-Op say about re-KYC?")
    assert state["banks_asked"] == ["Acme Co-Op"] and state["banks_missing"] == []


def test_follow_up_keeps_the_bank_from_the_rewrite(agent):
    history = [{"role": "user", "content": "How do I open a minor account?"},
               {"role": "assistant", "content": "Visit a branch with the documents."}]
    state = ask("My kid is 14. And is there a minimum balance for HDFC?", history)
    assert state["banks_missing"] == ["HDFC Bank"] and agent.calls[0] == "rewrite" and agent.web == 0


def test_questions_without_a_bank_still_use_the_web_tool(agent):
    agent.grade = "not_in_documents"
    ask("What does the RBI say about re-KYC for minors?")
    assert agent.web == 1
