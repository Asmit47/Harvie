import json
from unittest.mock import Mock

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from harvie.core.budget import count
from harvie.core.config import settings
from harvie.core.identity import reset_request_user_id, set_request_user_id
from harvie.nodes.generate_answer import _request
from harvie.nodes.tool_executor import tool_executor
from harvie.tools import turn_tools
from harvie.tools.pages import read_tool_page


def documents(question="Read Google Docs"):
    return {
        "user_input": question,
        "jev_decision": {"relevant_apps": ["docs"]},
        "tool_calls_used": 0,
    }


def read(call_id):
    return dict(name="google_docs_read_document", args={"document_id": "doc-1"}, id=call_id)


def test_tools_enforce_selection_cache_reads_and_page_results(as_user, monkeypatch):
    lookup = Mock(return_value="orchid " * 3000 + "FINAL SENTENCE")
    monkeypatch.setattr("harvie.integrations.google_docs.provider.google_docs_provider.read_document", lookup)
    state = documents()
    extra = dict(name="gmail_search_emails", args={"query": "inbox"}, id="unselected")
    state["messages"] = [SystemMessage("rules"), HumanMessage("Read Google Docs"),
                         AIMessage("", tool_calls=[read("first"), read("repeat"), extra])]
    config = {"configurable": {"thread_id": as_user + ":session"}, "metadata": {"lane": "chat"}}
    result = tool_executor(state, config)
    first, repeat, denied = result["messages"][-3:]
    assert [item.tool_call_id for item in (first, repeat, denied)] == ["first", "repeat", "unselected"]
    assert denied.status == "error"
    assert lookup.call_count == 1
    assert first.content == repeat.content and count(first.content) <= settings.TOOL_RESULT_TOKENS
    page = json.loads(first.content)
    assert page["partial"] and page["next_offset"]
    token = set_request_user_id("other-user")
    try:
        denied = read_tool_page.invoke({"ref": page["ref"], "offset": 0}, config)
        assert "unavailable" in denied
    finally:
        reset_request_user_id(token)

    followup = documents("Show more of that previous document")
    followup["result_refs"] = result["result_refs"]
    selected = turn_tools(followup)
    messages, _ = _request(followup, selected)
    assert any(t.name == "read_tool_page" for t in selected)
    assert page["ref"] in messages[0].content
    recovered = ""
    while page["next_offset"] is not None:
        page = json.loads(read_tool_page.invoke({"ref": page["ref"], "offset": page["next_offset"]}, config))
        recovered += page["text"]
    assert recovered.endswith("FINAL SENTENCE")
    assert lookup.call_count == 1


def test_accumulated_context_preserves_complete_latest_exchange(monkeypatch):
    monkeypatch.setattr(settings, "CONTEXT_WINDOW", 2400)
    monkeypatch.setattr(settings, "COMPLETION_RESERVE", 500)
    state = documents()
    state["tool_calls_used"] = 6
    state["messages"] = []
    for index in range(6):
        call = f"call-{index}"
        state["messages"].extend([AIMessage("", tool_calls=[read(call)]),
                                  ToolMessage("ORCHID " * 100, tool_call_id=call)])
    messages, size = _request(state, turn_tools(state))
    assert size <= 2400 - 500 - 256
    assert messages[-1].tool_call_id == "call-5"
    assert len(messages) < 14
    assert "Gmail query" not in messages[0].content
    assert all(messages[i].tool_calls[0]["id"] == messages[i+1].tool_call_id
               for i in range(2, len(messages), 2))
