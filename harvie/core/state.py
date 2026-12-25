from typing import Any, List, TypedDict


class HarvieState(TypedDict, total=False):
    # Core
    user_input: str
    session_id: str

    # Composed model context
    system_prompt: str
    request_mode: str
    response_context: dict
    attention_items: List[dict]
    jev_decision: dict

    # Tier 2, persisted by checkpointer
    conversation_history: List[dict]
    session_summary: str
    current_task: str
    session_title: str
    session_created_at: str
    session_updated_at: str
    onboarding_stage: str
    pending_profile_update: dict | None
    chat_request_id: str | None

    # Tool-call loop
    messages: List[Any]
    tool_calls_used: int
    completed_tool_actions: dict[str, str]
    result_refs: List[str]
    tool_failures: List[str]
    incomplete_reason: str
    approvals: List[str]

    # Routing flags
    tool_results: List[str]

    # Answer pipeline
    answer: str
    final_answer: str
