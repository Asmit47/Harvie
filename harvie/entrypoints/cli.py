from datetime import datetime, timezone
import sys

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import traceable

from harvie.core.config import settings
from harvie.core.graph import compiled_graph
from harvie.core.identity import get_request_user_id
from harvie.core.llm import fallback_llm
from harvie.core.llm_providers import AppModelError
from harvie.core.tracing import build_run_config
from harvie.core.turns import assistant_turn
from harvie.integrations.catalog import CONNECTORS, auth_toolkit_name, cli_name
from harvie.integrations.composio.session import IntegrationError, session_manager
from harvie.memory.tier2_session import generate_session_id, get_thread_config
from harvie.memory.tier3_knowledge import knowledge_base

SESSION_ID = generate_session_id()


def ask_harvie(user_input: str, session_id: str | None = None) -> str:
    """Send a question to Harvie and get the final answer."""
    sid = session_id or SESSION_ID
    config = build_run_config(
        get_thread_config(sid)["configurable"]["thread_id"],
        lane="cli",
        user_id=get_request_user_id() or settings.HARVIE_USER_ID,
        session_id=sid,
    )
    from harvie.core.jev import gate_turn
    from harvie.core.routing import handoff_context
    from harvie.api.routes.chat import ChatRequest, _delegate_work_reply, _progress_reply
    from uuid import uuid4

    decision = gate_turn(user_input).to_state()
    request = ChatRequest(message=user_input, request_id=uuid4().hex)
    if decision.get("progress"):
        return _progress_reply(request)["turns"][0]["content"]
    if decision["turn_kind"] == "work":
        snapshot = compiled_graph.get_state(config)
        plan = _delegate_work_reply(sid, request, decision, handoff_context(snapshot.values, user_input))
        return plan["turns"][0]["content"]
    try:
        result = compiled_graph.invoke({"user_input": user_input, "jev_decision": decision}, config=config)
    except AppModelError as exc:
        if exc.status == "free_usage_limit":
            from harvie.memory.conversation import read_state, write_state

            history = read_state(sid).get("conversation_history", [])
            write_state(sid, {"conversation_history": [*history, assistant_turn(str(exc), source="system")]})
        return str(exc)
    return result["final_answer"]


@traceable
def close_session(session_id: str | None = None) -> str | None:
    """Summarize the session and write facts worth remembering to Tier 3."""
    sid = session_id or SESSION_ID
    config = get_thread_config(sid)

    try:
        snapshot = compiled_graph.get_state(config)
        state = snapshot.values if snapshot else {}
    except Exception:
        state = {}

    history = state.get("conversation_history", [])
    if not history:
        print("No conversation to summarize.")
        return None

    conversation_text = "\n".join(f"{turn['role'].upper()}: {turn['content']}" for turn in history)
    messages = [
        SystemMessage(
            content=(
                "Summarize this conversation into key decisions, new knowledge, "
                "and action items. Be concise. Use bullet points. "
                "Focus on facts worth remembering long-term."
            )
        ),
        HumanMessage(content=conversation_text),
    ]
    summary = fallback_llm.invoke(messages).content

    knowledge_base.add(
        content=summary,
        metadata={
            "type": "session_summary",
            "session_id": sid,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
    print(f"Session {sid} summarized and written to Tier 3.")
    print(f"Summary:\n{summary}")
    return summary


def auth_toolkit(name: str) -> int:
    """Print an authorization URL for a Composio toolkit."""
    toolkit = auth_toolkit_name(name)
    if not toolkit:
        valid = ", ".join(cli_name(slug) for slug in CONNECTORS)
        print(f"Unknown auth target: {name}. Use one of: {valid}.")
        return 2

    try:
        flow = session_manager.start_authentication(toolkit)
        if flow.connected:
            print(f"{name} is already connected.")
            return 0
    except IntegrationError as exc:
        print(session_manager.structured_error(exc, toolkit))
        return 1

    print(f"Open this URL to connect {name}:")
    print(flow.authorization_url)
    input("Press Enter after authorization completes...")

    # Use the SDK's built-in polling for a robust post-auth check.
    if session_manager.wait_for_connection(flow.connection_request, timeout=30.0):
        print(f"{name} connected successfully.")
        return 0

    # Fallback: single check in case the connection raced ahead.
    try:
        if session_manager.is_connected(toolkit):
            print(f"{name} connected successfully.")
            return 0
    except IntegrationError as exc:
        print(session_manager.structured_error(exc, toolkit))
        return 1

    print(f"{name} is still not connected. Complete authorization and retry.")
    return 1


def main(argv: list[str] | None = None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["auth"]:
        if len(argv) != 2:
            print("Usage: python -m harvie auth " + "|".join(cli_name(slug) for slug in CONNECTORS))
            raise SystemExit(2)
        raise SystemExit(auth_toolkit(argv[1]))

    print("Harvie - type 'exit' to quit.\n")
    session_id = generate_session_id()

    while True:
        user_input = input("You: ").strip()
        if user_input.lower() in ("exit", "quit"):
            close_session(session_id)
            break
        answer = ask_harvie(user_input, session_id=session_id)
        print(f"Harvie: {answer}\n")


if __name__ == "__main__":
    main()
