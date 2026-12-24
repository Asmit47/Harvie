"""Shared, deterministic tool selection for both binding and execution."""

import re
from harvie.core.config import settings
from harvie.tools.pages import read_tool_page
from harvie.core.tool_registry import registry
from harvie.memory.tier3_knowledge import save_knowledge, search_knowledge
from harvie.tools.open_loops import open_loop_tools
from harvie.integrations.gmail.tools import gmail_tools
from harvie.integrations.google_calendar.tools import google_calendar_tools
from harvie.integrations.google_docs.tools import google_docs_tools
from harvie.integrations.google_drive.tools import google_drive_tools
from harvie.integrations.google_tasks.tools import google_tasks_tools
from harvie.integrations.connected_apps.tools import connected_apps_tools
from harvie.integrations.slack.tools import slack_tools
from harvie.integrations.stripe.tools import stripe_tools
from harvie.integrations.websearch.tools import websearch_tools

# Register all tool groups via the central registry
registry.register([search_knowledge, save_knowledge])
registry.register(open_loop_tools)
registry.register(gmail_tools)
registry.register(google_calendar_tools)
registry.register(google_docs_tools)
registry.register(google_drive_tools)
registry.register(google_tasks_tools)
registry.register(slack_tools)
registry.register(stripe_tools)
registry.register(connected_apps_tools)
registry.register(websearch_tools)

ALL_TOOLS = registry.get_all_tools()

# Tool groups the Jev gate can switch on. Keys mirror GATED_APPS in harvie.core.jev.
APP_GROUPS: dict[str, list] = {
    "knowledge": [search_knowledge, save_knowledge],
    "open_loops": list(open_loop_tools),
    "gmail": list(gmail_tools),
    "calendar": list(google_calendar_tools),
    "docs": list(google_docs_tools),
    "drive": list(google_drive_tools),
    "tasks": list(google_tasks_tools),
    "slack": list(slack_tools),
    "stripe": list(stripe_tools),
    "connected_apps": list(connected_apps_tools),
    "websearch": list(websearch_tools),
}

# Read-only requests should not expose a nearby write operation.
_WRITE_INTENT = {
    "gmail_send_email": r"send|forward",
    "gmail_reply_to_email": r"reply|respond",
    "gmail_draft_email": r"draft|compose",
    "gmail_modify_email": r"label|archive|mark|modify",
    "slack_send_message": r"send|post|reply|message",
    "google_calendar_create_event": r"create|book|add|invite|schedule (?:a|an|my|the)",
    "google_calendar_update_event": r"move|reschedule|update|change|edit",
    "google_calendar_delete_event": r"cancel|delete|remove",
    "google_docs_create_document": r"create|write|save|new",
    "google_tasks_create_task": r"create|add|new",
    "google_tasks_update_task": r"update|edit|mark|complete",
    "save_knowledge": r"remember (?:that|this)|save|store|keep in mind",
    "create_open_loop_tool": r"track|remind|add|create",
    "update_open_loop_tool": r"change|update|edit|move",
    "complete_open_loop_tool": r"complete|done|finish|close",
    "snooze_open_loop_tool": r"snooze|defer",
}


def tools_for_decision(decision: dict | None, text: str = "", *, pages=False) -> list:
    decision = decision or {}
    apps = set(decision.get("relevant_apps") or ())
    if decision.get("needs_knowledge"):
        apps.add("knowledge")
    if decision.get("has_commitment") or decision.get("needs_loops") == "all":
        apps.add("open_loops")
    if decision.get("turn_kind") == "work":
        text = text.split("\n---\n")[0]
    chosen = {}
    for app in sorted(apps):
        for candidate in APP_GROUPS.get(app, ()):
            pattern = _WRITE_INTENT.get(candidate.name)
            if pattern and (decision.get("turn_kind") == "work" or not re.search(r"\b(?:" + pattern + r")\b", text, re.I)):
                continue
            chosen[candidate.name] = candidate
    if pages:
        chosen[read_tool_page.name] = read_tool_page
    return [chosen[k] for k in sorted(chosen)]


def is_read_tool(name: str) -> bool:
    return name not in _WRITE_INTENT and name != "connected_app_run_tool"


def turn_tools(state: dict) -> list:
    if state.get("tool_calls_used", 0) >= settings.TOOL_CALL_LIMIT:
        return []
    text = state.get("user_input", "")
    pages = bool(state.get("result_refs")) and (state.get("tool_calls_used") or
        re.search(r"\b(more|details|page|continue|omitted|previous|rest|next|that)\b", text, re.I))
    return tools_for_decision(state.get("jev_decision"), text, pages=bool(pages))
