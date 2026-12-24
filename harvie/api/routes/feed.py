"""Feed and pending-action routes: Harvie's proactive surface."""

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from harvie.core.identity import get_request_user_id
from harvie.memory.feed import dismiss_feed_item, get_feed_item, list_feed, mark_all_read, mark_read, unread_count
from harvie.memory.pending_actions import (
    claim_action, classify_outcome, lock_action_task, record_outcome, settle_task,
    execute_approved,
    get_pending_action,
    list_pending_actions,
    update_pending_action,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _require_user_id() -> str:
    user_id = get_request_user_id()
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing authenticated user identity.")
    return user_id


class FeedItemDTO(BaseModel):
    id: str
    kind: str
    title: str
    body: str = ""
    priority: str = "medium"
    data: dict = {}
    open_loop_id: str | None = None
    task_id: str | None = None
    read: bool = False
    created_at: str = ""

    @classmethod
    def from_row(cls, row: dict) -> "FeedItemDTO":
        return cls(
            id=row["id"],
            kind=row["kind"],
            title=row["title"],
            body=row.get("body") or "",
            priority=row.get("priority") or "medium",
            data=row.get("data") or {},
            open_loop_id=row.get("open_loop_id"),
            task_id=row.get("task_id"),
            read=bool(row.get("read_at")),
            created_at=row.get("created_at") or "",
        )


class FeedResponse(BaseModel):
    items: list[FeedItemDTO]
    unread_count: int


class PendingActionDTO(BaseModel):
    version: str
    account: str | None = None
    execution_status: str | None = None
    id: str
    kind: str
    app: str
    tool: str
    arguments: dict = {}
    status: str
    source: str
    task_id: str | None = None
    result: str | None = None
    created_at: str = ""

    @classmethod
    def from_row(cls, row: dict) -> "PendingActionDTO":
        return cls(
            id=row["id"],
            kind=row["kind"],
            version=row["updated_at"],
            account=row.get("account"),
            execution_status=row.get("execution_status"),
            app=row["app"],
            tool=row["tool"],
            arguments=row.get("arguments") or {},
            status=row["status"],
            source=row.get("source") or "task",
            task_id=row.get("task_id"),
            result=row.get("result"),
            created_at=row.get("created_at") or "",
        )


class DecisionRequest(BaseModel):
    version: str | None = None


class EditActionRequest(DecisionRequest):
    arguments: dict = Field(default_factory=dict)


@router.get("/feed", response_model=FeedResponse)
def get_feed(include_read: bool = False, limit: int = 30) -> FeedResponse:
    user_id = _require_user_id()
    rows = list_feed(user_id, include_read=include_read, limit=limit)
    return FeedResponse(
        items=[FeedItemDTO.from_row(row) for row in rows],
        unread_count=unread_count(user_id),
    )


@router.post("/feed/{item_id}/read", response_model=FeedItemDTO)
def read_feed_item(item_id: str) -> FeedItemDTO:
    user_id = _require_user_id()
    row = mark_read(user_id, item_id) or get_feed_item(user_id, item_id)
    if not row or row.get("dismissed_at"):
        raise HTTPException(status_code=404, detail="Feed item not found.")
    return FeedItemDTO.from_row(row)


@router.post("/feed/read-all")
def read_all_feed() -> dict:
    user_id = _require_user_id()
    return {"marked_read": mark_all_read(user_id)}


@router.delete("/feed/{item_id}", status_code=204)
def dismiss_notice(item_id: str) -> None:
    dismiss_feed_item(_require_user_id(), item_id)


@router.get("/pending-actions", response_model=list[PendingActionDTO])
def get_pending_actions(status: str = "pending", limit: int = 20) -> list[PendingActionDTO]:
    user_id = _require_user_id()
    rows = list_pending_actions(user_id, status=status, limit=limit)
    return [PendingActionDTO.from_row(row) for row in rows]


@router.get("/pending-actions/{action_id}", response_model=PendingActionDTO)
def pending_action_status(action_id: str) -> PendingActionDTO:
    action = get_pending_action(_require_user_id(), action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Action not found.")
    return PendingActionDTO.from_row(action)


def _reviewed(action_id: str, request: DecisionRequest | None) -> tuple[str, str]:
    uid = _require_user_id()
    action = get_pending_action(uid, action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Action not found.")
    if not request or request.version != action["updated_at"] or action["status"] != "pending":
        raise HTTPException(status_code=409, detail="Refresh Notices to review the current action.")
    return uid, action["updated_at"]


@router.post("/pending-actions/{action_id}/approve", response_model=PendingActionDTO)
def approve_pending_action(action_id: str, request: DecisionRequest | None = None) -> PendingActionDTO:
    from harvie.integrations.composio.session import AuthenticationError, ConnectionRequiredError, ConfigurationError

    uid, version = _reviewed(action_id, request)
    action = claim_action(uid, action_id, version)
    if not action:
        raise HTTPException(status_code=409, detail="Action changed or already handled.")
    try:
        result = execute_approved(action)
        outcome = classify_outcome(result)
    except (AuthenticationError, ConnectionRequiredError, ConfigurationError):
        outcome, result = "failed", "Access unavailable. Check Connections."
    except Exception as exc:
        logger.warning("Could not verify action %s (%s)", action_id, type(exc).__name__)
        outcome, result = "unknown", "Check the destination before attempting another action."
    updated = record_outcome(action, outcome, result)
    return PendingActionDTO.from_row(updated)


@router.post("/pending-actions/{action_id}/reject", response_model=PendingActionDTO)
def reject_pending_action(action_id: str, request: DecisionRequest | None = None) -> PendingActionDTO:
    from harvie.core.db import transaction

    uid, version = _reviewed(action_id, request)
    with transaction() as conn:
        lock_action_task(conn, uid, action_id)
        updated = update_pending_action(uid, action_id, version=version, status="rejected")
        if not updated:
            raise HTTPException(status_code=409, detail="Action changed or already handled.")
        settle_task(conn, updated)
    return PendingActionDTO.from_row(updated)


@router.patch("/pending-actions/{action_id}", response_model=PendingActionDTO)
def edit_pending_action(action_id: str, request: EditActionRequest) -> PendingActionDTO:
    uid, version = _reviewed(action_id, request)
    updated = update_pending_action(uid, action_id, version=version, arguments=request.arguments)
    if not updated:
        raise HTTPException(status_code=409, detail="Action changed or already handled.")
    return PendingActionDTO.from_row(updated)
