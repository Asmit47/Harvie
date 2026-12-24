"""Cheap, unambiguous decisions shared by Chat and the command line."""
import re


def normalized(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").strip(" .!?").split())


def is_progress(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:please )?(?:what needs my attention(?: today)?|what(?:'s| is) (?:due(?: today)?|running in the background|the (?:status|update))|"
        r"(?:show |list )?(?:my )?(?:open loops|pending tasks|background (?:work|tasks)|commitments)|"
        r"(?:any )?updates?(?: on (?:my |that |the )?[\w -]+)?|(?:what(?:'s| is) the )?(?:status|progress)(?: of (?:my )?(?:tasks|work))?)",
        normalized(text),
    )) and not re.search(r"\b(email|gmail|inbox|slack|calendar|invoice|drive|github|news|weather)\b", normalized(text))


def wants_chat(text: str) -> bool:
    return bool(re.search(
        r"\b(don't|do not|never)\b.*\bbackground\b|\b(?:here in chat|in this chat)\b",
        normalized(text),
    ))


def wants_work(text: str) -> bool:
    value = normalized(text)
    if wants_chat(text):
        return False
    return bool(re.search(r"\bin (?:the )?background\b|\b(?:start|create|run|as) (?:a )?background (?:job|task)\b", value))


def complex_job(text: str) -> bool:
    return not wants_chat(text) and bool(re.search(r"\b(research|analy[sz]e|compare|investigate|review|gather|check)\b", text, re.I)
                and re.search(r"\b(prepare|report|brief|recommendations|compile|synthesi[sz]e|deliverable|competitors)\b", text, re.I))


def handoff_context(state: dict, text: str) -> dict:
    """Copy recent user constraints and already resolved identifiers only."""
    if not re.search(r"\b(those|these|them|that|this|it|above|earlier|same|both|previous)\b", text, re.I):
        return {}
    history = list(state.get("conversation_history") or [])
    if history and history[-1].get("content") == text:
        history.pop()
    turns = [t["content"][:500] for t in history[-6:] if t.get("role") == "user"]
    ids = {}
    for msg in state.get("messages", []):
        for call in getattr(msg, "tool_calls", []):
            for key, value in call["args"].items():
                if key.endswith("_id") and isinstance(value, str):
                    ids.setdefault(key, []).append(value[:200])
    return {"prior_user_context": turns[-3:], "source_ids": {k: list(dict.fromkeys(v))[-6:] for k, v in ids.items()}}
