from types import SimpleNamespace

import pytest

from harvie.core.context import build_context
from harvie.memory.tier3_knowledge import knowledge_base, select_memories, search_knowledge


def fact(key, memory, similarity=.85, **options):
    return SimpleNamespace(id=key, memory=memory, similarity=similarity, **options)


def test_recall_keeps_correction_removes_repeats_and_low_scores():
    candidates = [
        fact("a", "Old", .99, version=1),
        fact("b", "New", .83, root_memory_id="a", version=2),
        fact("c", " NEW. ", .8),
        fact("d", "Wrong", .779),
        fact("e", "Stale", .99, is_latest=False),
        fact("f", "Expired", .95, metadata={"expires_at":"2020-01-01T00:00:00Z"}),
    ]
    assert [i["content"] for i in select_memories(candidates, "Current?", .78, 5)] == ["New"]
    assert any("Old" in i["content"] for i in select_memories(candidates, "history", .78, 5))


@pytest.mark.parametrize("legacy", [True, False])
def test_supermemory_request_contract_and_isolation(monkeypatch, legacy):
    from harvie.core.identity import set_request_user_id, reset_request_user_id
    rows = {}
    def save(**kw):
        rows[kw["container_tag" if legacy else "namespace"]] = kw["content"]
    def search(**kw):
        assert kw["threshold"] == .78
        assert kw["q" if legacy else "query"] == "Color?"
        uid = kw["container_tag" if legacy else "namespace"]
        return SimpleNamespace(results=[fact("color", rows[uid])])
    monkeypatch.setattr(knowledge_base, "client", SimpleNamespace(
        add=save, search=SimpleNamespace(memories=search) if legacy else search))
    for uid in ("Ada", "Grace"):
        token = set_request_user_id(uid)
        try:
            assert knowledge_base.add(uid)
        finally:
            reset_request_user_id(token)
    token = set_request_user_id("Ada")
    try:
        assert knowledge_base.search("Color?")[0]["content"] == "Ada"
    finally:
        reset_request_user_id(token)


def test_unavailable_memory_and_relevant_history(as_user, monkeypatch):
    monkeypatch.setattr(knowledge_base, "client", SimpleNamespace(search=None))
    state = {"conversation_history": [{"role": "user", "content": text} for text in
                                      ("Unrelated", "Actually, use teal.", "What color did we decide?")]}
    text = state["conversation_history"][-1]["content"]
    result = build_context(text, state, {"needs_persona": False, "needs_knowledge": True})
    context = result["response_context"]
    assert "unavailable" in context["memory_status"]
    assert "unavailable" in search_knowledge.invoke({"query": "color"})
    assert "teal" in context["active_session"] and text not in context["active_session"]
    assert "Unrelated" not in context["active_session"]
    assert not build_context("hello", state)["response_context"]
