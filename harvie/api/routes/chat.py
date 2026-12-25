from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Any, List, Optional, cast
import json
import logging
import re
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from langchain_core.messages import SystemMessage
from langchain_core.runnables import RunnableConfig
from langsmith import trace, traceable

from harvie.api.routes.profile import ProfileResponse, profile_response
from harvie.api.routes.session import SessionDetail, create_session, get_session, list_sessions
from harvie.core.graph import compiled_graph
from harvie.core.identity import get_request_user_id
from harvie.core.jev import gate_turn
from harvie.core.routing import handoff_context
from harvie.tasks.runner import task_worker
from harvie.core.llm_providers import AppModelError, ProviderKeyError
from harvie.core.onboarding import WELCOME_SESSION_ID, completion_update, initial_state, normalize_onboarding_stage, plan_reply
from harvie.core.state import HarvieState
from harvie.core.tracing import annotate_current_run, build_run_config
from harvie.core.turns import assistant_turn, user_turn
from harvie.integrations.catalog import CONNECTORS, Toolkit, connection_card
from harvie.integrations.composio.session import IntegrationError, session_manager
from harvie.memory.conversation import conversation_lock, flush_profile_update, read_state, write_state
from harvie.memory.learning_worker import spawn_learning
from harvie.memory.persona import get_persona
from harvie.memory.tier2_session import get_thread_config
from harvie.memory.operational import attention_open_loops
from harvie.tasks.store import create_task, list_tasks

router = APIRouter()
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    prompt_id: str | None = None
    choice_id: str | None = None

    @field_validator("message")
    @classmethod
    def clean_message(cls, message: str) -> str:
        if not message.strip():
            raise ValueError("Enter a message before sending.")
        return message.strip()

    @model_validator(mode="after")
    def validate_choice(self):
        if bool(self.prompt_id) != bool(self.choice_id):
            raise ValueError("A choice must include its prompt ID.")
        return self


class StartChatRequest(BaseModel):
    timezone: str | None = Field(default=None, max_length=100)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("Use a valid IANA timezone.") from exc
        return value or None


class WorkspaceResponse(BaseModel):
    profile: ProfileResponse
    session: SessionDetail


class CompleteConnectionRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    toolkit: Toolkit


class CardDTO(BaseModel):
    id: str
    type: str  # 'calendar' | 'reminder' | 'task' | 'email' | 'mcp'
    title: str
    time: Optional[str] = None
    context: str
    actionLabel: Optional[str] = None
    actionUrl: Optional[str] = None
    priority: Optional[str] = "medium"  # 'low' | 'medium' | 'high'
    badge: Optional[str] = None
    zone: str  # 'left' | 'right'
    timestamp: str


class AttentionItemDTO(BaseModel):
    id: str
    type: str
    title: str
    priority: str
    due_at: Optional[str] = None
    reason: str
    source_id: Optional[str] = None


class ConnectionRequestDTO(BaseModel):
    toolkit: str
    label: str
    authorization_url: Optional[str] = None


class ChatResponse(BaseModel):
    answer: str
    session_id: str
    attention_items: List[AttentionItemDTO] = []
    open_loop_ids: List[str] = []
    cards: List[CardDTO] = []
    has_tool_calls: bool = False
    connection_request: Optional[ConnectionRequestDTO] = None
    session: SessionDetail
    profile: ProfileResponse
    response_source: str = "llm"
    task_id: Optional[str] = None


def _message_text(message: Any) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("text")
        )
    return str(content)


def extract_connection_request(result: dict, tool_results: List[str]) -> ConnectionRequestDTO | None:
    """Turn a provider's structured missing-connection error into UI data."""
    candidates = list(tool_results)
    candidates.extend(
        _message_text(message) for message in result.get("messages") or []
        if getattr(message, "type", None) == "tool"
    )

    for candidate in candidates:
        try:
            candidate = str(candidate)
            start, end = candidate.find("{"), candidate.rfind("}")
            if start < 0 or end <= start:
                continue
            payload = json.loads(candidate[start : end + 1])
        except (TypeError, ValueError):
            continue

        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            continue
        toolkit = error.get("toolkit")
        if toolkit == "calendar":
            toolkit = "googlecalendar"
        if not isinstance(toolkit, str) or toolkit not in CONNECTORS or error.get("type") != "ConnectionRequiredError":
            continue
        return ConnectionRequestDTO(
            toolkit=toolkit,
            label=cast(str, CONNECTORS[toolkit]["label"]),
            authorization_url=error.get("authorization_url"),
        )
    return None


def approval_cards(result: dict) -> list[CardDTO]:
    """Only stored proposals are reflected as actions in the UI."""
    ts = time.strftime("%H:%M")
    return [
        CardDTO(
            id=f"approval-{action_id}",
            type="task",
            title="Approval needed",
            time=ts,
            context="Review the proposed action in Notices.",
            badge="Awaiting approval",
            priority="medium",
            zone="right",
            timestamp=ts,
        )
        for action_id in dict.fromkeys(result.get("approvals", []))
    ]

def _ensure_welcome(persona: dict, timezone: str | None = None) -> str:
    state = read_state(WELCOME_SESSION_ID)
    if not state:
        state = write_state(WELCOME_SESSION_ID, initial_state(persona, timezone))
    flush_profile_update(WELCOME_SESSION_ID, state)
    return WELCOME_SESSION_ID


def _workspace_response(session_id: str) -> WorkspaceResponse:
    return WorkspaceResponse(profile=profile_response(), session=get_session(session_id))


@router.post("/chat/start", response_model=WorkspaceResponse)
def start_chat(request: StartChatRequest | None = None) -> WorkspaceResponse:
    """Idempotently initialize the welcome or resume the user's latest thread."""
    with conversation_lock():
        persona = get_persona()
        if not persona["onboarding_complete"]:
            session_id = _ensure_welcome(persona, request.timezone if request else None)
        else:
            sessions = list_sessions()
            if sessions:
                session_id = sessions[0].id
                flush_profile_update(session_id, read_state(session_id))
            else:
                session_id = create_session().id
                name = persona["profile"]["name"]["value"]
                write_state(session_id, {"conversation_history": [assistant_turn(
                    f"Hey, {name}. What are we working on?" if name else "Hey. What are we working on?",
                    source="system",
                )]})
        return _workspace_response(session_id)


def _selected_choice(state: dict, request: ChatRequest) -> dict | None:
    if not request.choice_id:
        return None
    prompt = next((turn for turn in state.get("conversation_history", []) if turn.get("id") == request.prompt_id), None)
    choice = next((item for item in (prompt or {}).get("choices", []) if item["id"] == request.choice_id), None)
    if not choice or choice["value"] != request.message:
        raise HTTPException(status_code=422, detail="This conversation choice is invalid.")
    if choice["kind"] == "onboarding" and normalize_onboarding_stage(choice.get("stage")) != state.get("onboarding_stage"):
        raise HTTPException(status_code=409, detail="That welcome step is already finished. Continue with the latest message.")
    return choice


def _chat_response(session_id: str, request: ChatRequest, replies: list[dict], result: dict | None = None) -> ChatResponse:
    result = result or {}
    answer = "\n\n".join(turn["content"] for turn in replies)
    tool_results = result.get("tool_results") or []
    connection = extract_connection_request(result, tool_results)
    return ChatResponse(
        answer=answer,
        task_id=replies[0].get("task_id") if replies else None,
        session_id=session_id,
        session=get_session(session_id),
        profile=profile_response(),
        response_source=replies[0].get("source", "llm") if replies else "llm",
        attention_items=result.get("attention_items") or [],
        open_loop_ids=[item["id"] for item in result.get("response_context", {}).get("relevant_open_loops", [])],
        cards=approval_cards(result),
        has_tool_calls=bool(tool_results or any(getattr(message, "tool_calls", None) for message in result.get("messages", []))),
        connection_request=connection,
    )


def _finish_llm_turn(session_id: str, state: dict, request: ChatRequest) -> dict:
    """Also usable after a crash between the graph's reply and API enrichment."""
    history = list(state.get("conversation_history", []))
    connection = extract_connection_request(state, state.get("tool_results") or [])
    updates = {}
    if connection and not history[-1].get("connections"):
        history[-1] = {**history[-1], "connections": [connection_card(connection.toolkit, request.message)]}
        updates["conversation_history"] = history
    if state.get("onboarding_stage") == "connections" and not connection:
        updates.update(completion_update())
    if updates:
        state = write_state(session_id, updates)
    return flush_profile_update(session_id, state)


def _jev_state_summary(state: dict) -> str:
    """Cheap context for the gate: recent turns, not the whole session."""
    history = state.get("conversation_history", []) or []
    recent = [f"{turn.get('role', 'user')}: {turn.get('content', '')[:200]}" for turn in history[-4:]]
    return "\n".join(recent)


def _message_trace_inputs(inputs: dict) -> dict:
    request = inputs.get("request")
    message = getattr(request, "message", None)
    return {"message": message or ""}


def _plan_trace_outputs(plan: dict) -> dict:
    if not isinstance(plan, dict):
        return {"answer": ""}
    turns = plan.get("turns") or []
    answer = "\n\n".join(turn.get("content", "") for turn in turns if isinstance(turn, dict))
    outputs = {"answer": answer}
    if plan.get("task_id"):
        outputs["task_id"] = plan["task_id"]
    return outputs


@traceable(
    name="harvie:chat_progress",
    run_type="chain",
    process_inputs=_message_trace_inputs,
    process_outputs=_plan_trace_outputs,
)
def _progress_reply(request: ChatRequest) -> dict:
    """Deterministic progress answer over tasks and tracked loops - no LLM."""
    tasks = list_tasks(get_request_user_id() or "", include_inactive=False, limit=5)
    topic = re.search(r"updates? on (?:my |that |the )?(.+)", request.message.strip(" ?."), re.I)
    if topic:
        query = topic.group(1).casefold()
        tasks = [t for t in list_tasks(get_request_user_id() or "", include_inactive=True, limit=100)
                 if query in t["title"].casefold()]
        if len(tasks) > 1:
            return {"turns": [assistant_turn("Which task do you mean? " + " or ".join(t["title"] for t in tasks[:3]), source="system")]}
    lines = []
    for task in tasks:
        status = task["status"].replace("_", " ")
        summary = (task.get("result_summary") or "").strip()
        progress = task.get("progress") or []
        last_step = progress[-1].get("step") if progress else ""
        detail = summary or last_step or "in progress"
        lines.append(f"- **{task['title']}** - {status}: {detail[:220]}")
    due = attention_open_loops()
    if topic:
        due = [item for item in due if query in item["title"].casefold()]
        if not tasks and not due:
            return {"turns": [assistant_turn("I couldn’t find a matching tracked task or due follow-up.", source="system")]}
    if due:
        due_lines = ", ".join(loop["title"] for loop in due[:4])
        lines.append(f"- Due soon: {due_lines}")
    if not lines:
        plan = {"turns": [assistant_turn("Nothing in flight right now - no background tasks or due follow-ups.", source="system")]}
    else:
        plan = {"turns": [assistant_turn("Here's where things stand:\n" + "\n".join(lines), source="system")]}
    return plan


@traceable(
    name="harvie:delegate_work",
    run_type="chain",
    process_inputs=_message_trace_inputs,
    process_outputs=_plan_trace_outputs,
)
def _delegate_work_reply(session_id: str, request: ChatRequest, decision: dict, handoff: dict) -> dict:
    """Queue the objective on the work lane and answer immediately."""
    if not task_worker.running:
        return {"turns": [assistant_turn("Background Work is unavailable. No job was queued.", source="system")]}
    title = request.message.strip()
    title = title[0].upper() + title[1:] if title else "Background task"
    task = create_task(
        get_request_user_id() or "",
        title[:80],
        request.message.strip(),
        origin_session_id=session_id,
        request_id=request.request_id,
        jev_decision=decision,
        handoff=handoff,
    )
    reply = assistant_turn(
        f'Background task “{task["title"]}” is {task["status"].replace("_", " ")}. '
        "Ask for an update any time. External changes will wait for your approval in Notices.",
        source="system",
        task_id=task["id"],
    )
    return {"turns": [reply], "task_id": task["id"]}


@router.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """One LangSmith root per request so gate, graph, status, and delegation nest under it."""
    with trace(
        "harvie:chat",
        run_type="chain",
        tags=["chat"],
        inputs={"message": request.message},
        metadata={"lane": "chat"},
    ) as run:
        response = _chat_locked(request)
        if run is not None:
            run.end(outputs={"answer": response.answer})
        return response


def _chat_locked(request: ChatRequest) -> ChatResponse:
    with conversation_lock():
        persona = get_persona()
        session_id = request.session_id
        if not session_id:
            session_id = _ensure_welcome(persona) if not persona["onboarding_complete"] else create_session().id
        state = read_state(session_id)
        if not state:
            raise HTTPException(status_code=404, detail="Session not found.")
        state = flush_profile_update(session_id, state)
        if persona["onboarding_complete"] and state.get("onboarding_stage") not in (None, "complete"):
            state = write_state(session_id, {"onboarding_stage": "complete"})

        request_id = request.request_id or uuid4().hex
        annotate_current_run(
            lane="chat",
            user_id=get_request_user_id() or "",
            session_id=session_id,
            request_id=request_id,
        )
        request = request.model_copy(update={"request_id": request_id})
        turn_id = f"user:{request_id}"
        history = list(state.get("conversation_history", []))
        previous = next((turn for turn in history if turn.get("id") == turn_id), None)
        if previous and previous["content"] != request.message:
            raise HTTPException(status_code=409, detail="This request ID was already used for another message.")
        if previous and previous.get("choice_id"):
            if request.choice_id and (request.choice_id, request.prompt_id) != (previous["choice_id"], previous["prompt_id"]):
                raise HTTPException(status_code=409, detail="This request ID was already used for another choice.")
            request = request.model_copy(update={"choice_id": previous["choice_id"], "prompt_id": previous["prompt_id"]})
        replies = [turn for turn in history if turn.get("reply_to") == turn_id]
        if replies:
            latest_reply = history[-1].get("id") == replies[-1].get("id")
            if latest_reply and replies[0].get("source") == "llm":
                state = _finish_llm_turn(session_id, state, request)
                replies = [turn for turn in state["conversation_history"] if turn.get("reply_to") == turn_id]
            return _chat_response(session_id, request, replies, state if latest_reply and replies[0].get("source") == "llm" else None)

        choice = _selected_choice(state, request)
        if not previous:
            history.append({
                **user_turn(request.message, request_id),
                "prompt_id": request.prompt_id,
                "choice_id": request.choice_id,
            })
            state = write_state(session_id, {"conversation_history": history})
        plan = plan_reply(state, request.message, choice)
        if plan:
            replies = [{**turn, "reply_to": turn_id} for turn in plan.pop("turns")]
            state = write_state(session_id, {**plan, "conversation_history": history + replies})
            flush_profile_update(session_id, state)
            return _chat_response(session_id, request, replies)

        # Resume the saved decision before routing. A retry must not queue new work.
        thread_config = cast(RunnableConfig, get_thread_config(session_id))
        resume = bool(previous and state.get("chat_request_id") == request_id
                      and compiled_graph.get_state(thread_config).next)
        decision = state.get("jev_decision") if resume else None
        if persona["onboarding_complete"] and not resume:
            decision = gate_turn(
                request.message,
                session_summary=_jev_state_summary({**state, "conversation_history": history[:-1]}),
                loop_titles=[loop["title"] for loop in (state.get("response_context", {}) or {}).get("relevant_open_loops", [])],
            ).to_state()
            annotate_current_run(jev_decision=decision)
            if decision["turn_kind"] == "work":
                plan = _delegate_work_reply(session_id, request, decision, handoff_context(state, request.message))
            elif decision.get("progress"):
                plan = _progress_reply(request)
            else:
                plan = None
            if plan:
                replies = [{**turn, "reply_to": turn_id} for turn in plan["turns"]]
                write_state(session_id, {"conversation_history": history + replies})
                if plan.get("task_id"):
                    spawn_learning(get_request_user_id() or "", request_id, request.message, decision)
                return _chat_response(session_id, request, replies)

        try:
            graph_input: HarvieState = {"user_input": request.message, "chat_request_id": request_id}
            if decision:
                graph_input["jev_decision"] = decision
            result = compiled_graph.invoke(
                None if resume else graph_input,
                config=build_run_config(
                    thread_config["configurable"]["thread_id"],
                    lane="chat",
                    user_id=get_request_user_id() or "",
                    session_id=session_id,
                    request_id=request_id,
                    jev_decision=decision,
                ),
            )
        except AppModelError as exc:
            if exc.status != "free_usage_limit":
                status_code = 504 if exc.status == "timeout" else 503
                raise HTTPException(status_code=status_code, detail=str(exc)) from None
            result = read_state(session_id)
            replies = [assistant_turn(str(exc), source="system", reply_to=turn_id, settings_view="api-keys")]
            write_state(session_id, {"conversation_history": history + replies, "chat_request_id": None})
            return _chat_response(session_id, request, replies, result if result.get("chat_request_id") == request_id else None)
        except ProviderKeyError:
            raise
        except Exception as exc:
            logger.exception("Could not generate a chat reply")
            raise HTTPException(status_code=503, detail="Harvie couldn't reply just now. Your message is saved; try again.") from exc

        state = _finish_llm_turn(session_id, dict(result), request)
        spawn_learning(get_request_user_id() or "", request_id, request.message, decision)
        replies = [turn for turn in state.get("conversation_history", []) if turn.get("reply_to") == turn_id]
        return _chat_response(session_id, request, replies, result)


@router.post("/chat/connections/complete", response_model=WorkspaceResponse)
def complete_connection(request: CompleteConnectionRequest) -> WorkspaceResponse:
    """Record OAuth completion only after Composio verifies this user's account."""
    with conversation_lock():
        state = read_state(request.session_id)
        if not state:
            raise HTTPException(status_code=404, detail="Session not found.")
        state = flush_profile_update(request.session_id, state)
        history = list(state.get("conversation_history", []))
        card = next((
            card for turn in reversed(history) for card in turn.get("connections", [])
            if card["toolkit"] == request.toolkit
        ), None)
        if not card:
            raise HTTPException(status_code=422, detail="This app hasn't been offered in this conversation.")
        try:
            connected = session_manager.is_connected(request.toolkit)
        except IntegrationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not connected:
            raise HTTPException(status_code=409, detail="This account isn't connected yet. Finish approving access first.")
        confirmation_id = f"connection:{request.toolkit}"
        if any(turn.get("id") == confirmation_id for turn in history) and state.get("onboarding_stage") != "connections":
            return _workspace_response(request.session_id)
        if not any(turn.get("id") == confirmation_id for turn in history):
            resume = card.get("resume_message")
            choices = [{"id": "resume-request", "label": "Continue my request", "value": resume, "kind": "message"}] if resume else []
            history.append(assistant_turn(
                f"{card['label']} is connected. Want me to continue your request?" if resume else f"{card['label']} is connected. What should we tackle first?",
                id=confirmation_id,
                source="system",
                choices=choices,
            ))
        updates = {"conversation_history": history}
        if state.get("onboarding_stage") == "connections":
            updates.update(completion_update())
        if state.get("chat_request_id"):
            verified = f"\n\nVerified connection: {card['label']} is now connected for this user. Continue the pending request using existing tool results; retry only tools that previously reported a missing connection."
            updates["system_prompt"] = state.get("system_prompt", "") + verified
            messages = list(state.get("messages") or [])
            if messages and isinstance(messages[0], SystemMessage):
                messages[0] = messages[0].model_copy(update={"content": str(messages[0].content) + verified})
                updates["messages"] = messages
        state = write_state(request.session_id, updates, preserve_pending=True)
        flush_profile_update(request.session_id, state)
        return _workspace_response(request.session_id)
