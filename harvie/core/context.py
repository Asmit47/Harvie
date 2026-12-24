"""Intent-led context assembly; attention is intentionally kept separate.

A Jev gate decision (harvie.core.jev) selects what gets loaded: persona,
session memory, open loops, and long-term knowledge can each be skipped for
turns that don't need them. Without a decision the loader keeps its original
always-on behavior.
"""

import re

from harvie.core.config import settings
from harvie.core.budget import clip
from harvie.core.routing import normalized
from harvie.memory.operational import list_open_loops
from harvie.memory.tier1_persona import get_tier1_context
from harvie.memory.tier2_session import get_tier2_context
from harvie.memory.tier3_knowledge import knowledge_base, MemoryUnavailable


def detect_request_mode(text: str) -> str:
    value = text.lower()
    if any(word in value for word in ("research", "compare", "investigate", "why does", "analyze")):
        return "research"
    if any(word in value for word in ("status", "checkup", "what's due", "what is due", "open loop", "follow up", "follow-up")):
        return "status"
    if any(word in value for word in ("add", "create", "complete", "snooze", "schedule", "send", "draft")):
        return "action"
    if "?" in value or value.startswith(("what", "who", "when", "where", "how")):
        return "answer"
    return "chat"


def _needs_knowledge(text: str, mode: str) -> bool:
    return mode == "research" or bool(re.search(r"\b(remember|decided|previous|past|preference|project|history)\b", text, re.I))


def _relevant_loops(text: str, mode: str, needs_loops: str = "relevant") -> list[dict]:
    if needs_loops == "none":
        return []
    if mode == "status" or needs_loops == "all":
        return list_open_loops(limit=settings.OPEN_LOOP_CONTEXT_LIMIT)
    words = [word for word in re.findall(r"[\w-]{4,}", text.lower()) if word not in {"that", "this", "with", "from", "what", "when"}]
    if mode == "action" or not words:
        return []
    matches = list_open_loops(query=words[0], limit=settings.OPEN_LOOP_CONTEXT_LIMIT)
    return matches


def build_context(user_input: str, state: dict, decision: dict | None = None) -> dict:
    decision = decision or {}
    mode = decision.get("mode") or detect_request_mode(user_input)

    response_context: dict = {}
    if normalized(user_input) in {"hello", "hi", "hey", "thanks", "thank you"}:
        return {"mode": mode, "response_context": {}, "attention_items": []}
    if decision.get("needs_persona", True):
        response_context["persona"] = clip(get_tier1_context(user_input), 400)
    history = list(state.get("conversation_history") or [])
    if history and history[-1]["role"] == "user" and history[-1]["content"] == user_input:
        history.pop()
    words = set(re.findall(r"\b[\w-]{4,}\b", user_input.casefold())) - {"what", "this", "from", "that", "have", "your", "with"}
    followup = re.search(r"\b(it|that|those|them|same|again|above|yes|instead|continue|both|previous)\b", user_input, re.I)
    chosen = []
    for i, turn in enumerate(history):
        content = turn["content"]
        if ((followup and i >= len(history)-4) or words.intersection(content.casefold().split())
                or (i >= len(history)-6 and re.search(r"\b(instead|correction|don't|never|must|actually)\b", content, re.I))):
            chosen.append(turn)
    if chosen or (followup and state.get("session_summary")) or state.get("current_task"):
        session = get_tier2_context({**state, "conversation_history": chosen[-8:]})
        response_context["active_session"] = clip(session, 1400)

    needs_loops = decision.get("needs_loops", "relevant")
    want_loops = needs_loops == "all" or "open_loops" in decision.get("relevant_apps", ()) or decision.get("has_commitment")
    loops = _relevant_loops(user_input, mode, needs_loops) if want_loops else []
    if loops:
        response_context["relevant_open_loops"] = [
            {k: clip(str(item[k]), 80) for k in ("id", "title", "due_at", "status") if item.get(k)}
            for item in loops
        ]

    needs_knowledge = decision.get("needs_knowledge")
    if needs_knowledge is None:
        needs_knowledge = _needs_knowledge(user_input, mode)
    if needs_knowledge:
        try:
            memories = knowledge_base.search(user_input, limit=settings.SUPERMEMORY_CONTEXT_LIMIT)
        except MemoryUnavailable:
            memories = []
            response_context["memory_status"] = "Saved memory unavailable. Do not infer that nothing was saved."
        if memories:
            response_context["relevant_long_term_knowledge"] = memories

    return {"mode": mode, "response_context": response_context, "attention_items": []}
