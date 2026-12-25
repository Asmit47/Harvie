"""Execute only the selected tools. Preserve one result per call ID."""
import json

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig

from harvie.core.config import settings
from harvie.core.state import HarvieState
from harvie.core.tracing import annotate_current_run
from harvie.integrations.effects import proposal_scope
from harvie.tools import turn_tools, is_read_tool
from harvie.tools.pages import bounded_result


def _key(call):
    return (call["name"], json.dumps(call["args"], sort_keys=True))


def _prior_results(messages, completed_actions):
    calls, cache = {}, {}
    for msg in messages:
        for call in getattr(msg, "tool_calls", []):
            if not is_read_tool(call["name"]):
                cache.clear()
            calls[call["id"]] = _key(call)
        if isinstance(msg, ToolMessage) and msg.tool_call_id in calls and msg.status == "success":
            key = calls[msg.tool_call_id]
            if is_read_tool(key[0]):
                cache[key] = msg.content
            else:
                completed_actions.setdefault(json.dumps(key), msg.content)
    return cache


def tool_executor(state: HarvieState, config: RunnableConfig) -> HarvieState:
    messages = list(state["messages"])
    selected = {t.name: t for t in turn_tools(state)}
    completed_actions = dict(state.get("completed_tool_actions", {}))
    cache = _prior_results(messages[:-1], completed_actions)
    used = state.get("tool_calls_used", 0)
    failures = list(state.get("tool_failures", []))
    approvals = list(state.get("approvals", []))
    refs = list(state.get("result_refs", []))
    connection_errors = list(state.get("tool_results", []))
    lane = config.get("metadata", {}).get("lane", "unknown")
    if state.get("jev_decision", {}).get("turn_kind") == "work":
        lane = "work"
    token = proposal_scope.set((lane, f"{state.get('session_id')}:{state.get('chat_request_id')}"))
    hits = 0
    try:
        for call in messages[-1].tool_calls:
            name = call["name"]
            key = _key(call)
            action_key = json.dumps(key) if not is_read_tool(name) else None
            used += 1
            failed = True
            if name not in selected or used > settings.TOOL_CALL_LIMIT:
                content = '{"ok":false,"effect":"none","error":"Tool unavailable for this request"}'
            elif key in cache:
                hits += 1
                content, failed = cache[key], False
            elif action_key in completed_actions:
                hits += 1
                content, failed = completed_actions[action_key], False
            else:
                try:
                    raw = selected[name].invoke(call["args"], config=config)
                    raw = raw if isinstance(raw, str) else json.dumps(raw, default=str)
                    try:
                        data = json.loads(raw)
                    except ValueError:
                        data = None
                    if not isinstance(data, dict):
                        data = {}
                    if not is_read_tool(name) and data.get("status") == "pending" and data.get("action_id") and data.get("effect") == "none":
                        approvals.append(str(data["action_id"]))
                    error = data.get("error")
                    if isinstance(error, dict) and error.get("type") == "ConnectionRequiredError":
                        connection_errors.append(raw)
                    failed = bool(data.get("error") or data.get("ok") is False or raw.startswith(("Error", "Failed")))
                    content, ref = bounded_result(raw, config)
                    if ref:
                        refs.append(f"{ref} ({name})")
                    if action_key is not None:
                        cache.clear()
                        if not failed:
                            completed_actions[action_key] = content
                    elif not failed:
                        cache[key] = content
                except Exception as exc:
                    content = json.dumps({"ok": False, "error": type(exc).__name__,
                                          "resolution": "Check inputs or report incomplete results."})
            if failed:
                failures.append(name)
            messages.append(ToolMessage(content=content, name=name, tool_call_id=call["id"],
                                        status="error" if failed else "success"))
    finally:
        proposal_scope.reset(token)
    annotate_current_run(tool_calls_used=used, reused_results=hits)
    return {**state, "messages": messages, "tool_calls_used": used, "tool_failures": failures,
            "completed_tool_actions": completed_actions, "result_refs": refs[-4:],
            "approvals": approvals, "tool_results": connection_errors[-4:]}
