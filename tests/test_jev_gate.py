"""Jev gate: fallback behavior, decision parsing, and tool subsetting."""

from harvie.core.jev import JevTurnDecision, _fallback_decision, gate_turn
from harvie.tools import ALL_TOOLS, APP_GROUPS, tools_for_decision


def test_fallback_without_key_is_keyword_based(monkeypatch):
    monkeypatch.setattr("harvie.core.jev.jev_enabled", lambda: False)
    decision = gate_turn("what's due today?")
    assert decision.source == "fallback"
    assert decision.mode in ("status", "answer")
    assert decision.needs_loops == "all"  # status-style questions load loops


def test_fallback_maps_apps_from_keywords():
    decision = _fallback_decision("search my email from alice about the invoice")
    assert "gmail" in decision.relevant_apps
    assert "stripe" not in decision.relevant_apps
    assert "calendar" not in decision.relevant_apps


def test_explicit_briefing_uses_selected_tools():
    decision = _fallback_decision("give me the daily briefing")
    assert decision.relevant_apps == {"gmail", "calendar"}


def test_fallback_detects_commitments():
    decision = _fallback_decision("I'll send the report by tomorrow, remind me")
    assert decision.has_commitment is True


def test_fallback_does_not_flag_preference_for_hello():
    decision = _fallback_decision("hello")
    assert decision.has_preference_signal is False
    assert decision.has_commitment is False


def test_fallback_flags_stated_preferences():
    decision = _fallback_decision("I prefer short replies from now on")
    assert decision.has_preference_signal is True


def test_gate_turn_fallback_does_not_learn_from_hello(monkeypatch):
    monkeypatch.setattr("harvie.core.jev.jev_enabled", lambda: False)
    decision = gate_turn("hello")
    assert decision.source == "fallback"
    assert decision.has_preference_signal is False


def test_gate_turn_degrades_when_jev_fails(monkeypatch):
    monkeypatch.setattr("harvie.core.jev.jev_evaluate", lambda state, questions: None)
    decision = gate_turn("draft an email to the team")
    assert decision.source == "fallback"


def test_gate_turn_parses_jev_answers(monkeypatch):
    def fake_answers(state, questions):
        assert "turn_kind" in questions and "app_gmail" in questions
        return {
            "turn_kind": {"choice": "work"},
            "mode": {"choice": "action"},
            "checkup": {"noul": 0.0},
            "needs_knowledge": {"noul": 1.0},
            "needs_loops": {"choice": "none"},
            "needs_persona": {"noul": 0.0},
            "model_tier": {"choice": "quick"},
            "has_preference_signal": {"noul": 1.0},
            "has_commitment": {"noul": 0.0},
            "urgency": {"score": 3.0},
            "app_gmail": {"noul": 1.0},
            "app_calendar": {"noul": 0.0},
        }

    monkeypatch.setattr("harvie.core.jev.jev_evaluate", fake_answers)
    decision = gate_turn("email alice the pricing")
    assert decision.source == "jev"
    assert decision.turn_kind == "work"
    assert decision.mode == "action"
    assert decision.needs_loops == "none"
    assert decision.needs_persona is False
    assert decision.model_tier == "deep"
    assert decision.urgency == 3
    assert decision.relevant_apps == {"gmail"}


def test_quick_tier_is_for_simple_tasks_and_never_research(monkeypatch):
    assert _fallback_decision("Good morning").model_tier == "quick"
    assert _fallback_decision("Classify this review: excellent").model_tier == "quick"
    assert _fallback_decision("Tell me about your approach").model_tier == "deep"
    monkeypatch.setattr("harvie.core.jev.jev_evaluate", lambda *args: {
        "mode": {"choice": "research"}, "model_tier": {"choice": "quick"},
    })
    assert gate_turn("Compare A with B").model_tier == "deep"


def test_gate_turn_ignores_malformed_answers(monkeypatch):
    monkeypatch.setattr("harvie.core.jev.jev_evaluate", lambda state, questions: {"turn_kind": {"choice": "hacker"}, "urgency": {"score": "nine"}})
    decision = gate_turn("hello")
    assert decision.turn_kind == "chat"
    assert decision.urgency == 1


def test_decision_to_state_roundtrip():
    decision = JevTurnDecision(relevant_apps={"gmail"}, progress=True)
    state = decision.to_state()
    assert state["relevant_apps"] == ["gmail"]
    assert state["progress"] is True


def test_tools_for_fallback_are_scoped():
    assert not tools_for_decision({"source": "fallback"})
    assert not tools_for_decision(None)
    schedule = _fallback_decision("What is on my schedule today?").to_state()
    names = {tool.name for tool in tools_for_decision(schedule, "What is on my schedule today?")}
    assert "google_calendar_list_todays_events" in names
    assert all(name.startswith("google_calendar_") for name in names)


def test_selected_write_matches_intent():
    decision = {"source": "jev", "relevant_apps": ["gmail"]}
    names = {t.name for t in tools_for_decision(decision, "Search Gmail")}
    assert "gmail_search_emails" in names and "gmail_send_email" not in names
    names = {t.name for t in tools_for_decision(decision, "Send email to Ada")}
    assert "gmail_send_email" in names and "gmail_modify_email" not in names


def test_every_group_resolves_to_registered_tools():
    all_names = {tool.name for tool in ALL_TOOLS}
    for app, tools in APP_GROUPS.items():
        for tool in tools:
            assert tool.name in all_names, f"{app} group has unregistered tool {tool.name}"
