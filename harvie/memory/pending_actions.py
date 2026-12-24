"""Pending actions: outbound work that waits for explicit user approval.

The work lane and the heartbeat propose; the user approves from the feed.
Approval executes through the same rails as live tool calls: curated apps only
run allowlisted actions, directory apps only run their own prefixed slugs.
"""

import json
import logging
import re
import uuid
from datetime import datetime, timezone

from harvie.core.db import get_db_connection

logger = logging.getLogger(__name__)

ACTION_STATUSES = {"pending", "approved", "rejected", "expired"}
SLUG = re.compile(r"^[A-Z0-9_]{1,255}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_pending_action(
    user_id: str,
    *,
    kind: str,
    app: str,
    tool: str,
    arguments: dict,
    source: str = "task",
    task_id: str | None = None,
    operation_scope: str | None = None,
    account: str | None = None,
) -> dict:
    action_id = uuid.uuid4().hex[:16]
    app = app.strip().lower()
    tool = tool.strip().upper()
    if not app or not SLUG.match(tool):
        raise ValueError("A pending action needs a valid app and tool slug.")
    if operation_scope or task_id:
        key = json.dumps([user_id, source, operation_scope or task_id, app, tool, arguments, account], sort_keys=True)
        action_id = uuid.uuid5(uuid.NAMESPACE_URL, key).hex
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pending_actions (
                    id, user_id, kind, app, tool, arguments, status, source,
                    task_id, feed_item_id, result, created_at, updated_at, account
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'pending', %s, %s, NULL, NULL, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                RETURNING *
                """,
                (
                    action_id, user_id, kind.strip()[:64], app, tool,
                    json.dumps(arguments or {}), source, task_id, _now(), _now(), account,
                ),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
    return get_pending_action(user_id, action_id) or {}


def get_pending_action(user_id: str, action_id: str) -> dict | None:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM pending_actions WHERE id = %s AND user_id = %s", (action_id, user_id))
            row = cur.fetchone()
            return dict(row) if row else None


def list_pending_actions(user_id: str, *, status: str = "pending", limit: int = 20) -> list[dict]:
    query = "SELECT * FROM pending_actions WHERE user_id = %s"
    values: list = [user_id]
    if status:
        query += " AND status = %s"
        values.append(status)
    query += " ORDER BY created_at DESC LIMIT %s"
    values.append(max(1, min(limit, 100)))
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, values)
            return [dict(row) for row in cur.fetchall()]


def update_pending_action(user_id: str, action_id: str, *, version: str | None = None, **changes) -> dict | None:
    allowed = {"kind", "arguments", "status", "result", "decided_at"}
    updates = {key: value for key, value in changes.items() if key in allowed and value is not None}
    if not updates:
        return get_pending_action(user_id, action_id)
    if "status" in updates and updates["status"] not in ACTION_STATUSES:
        raise ValueError(f"status must be one of: {', '.join(sorted(ACTION_STATUSES))}")
    if "arguments" in updates:
        updates["arguments"] = json.dumps(updates["arguments"])
    updates["updated_at"] = _now()
    guard = " AND updated_at = %s" if version else ""
    columns = ", ".join(f"{key} = %s" for key in updates)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE pending_actions SET {columns} WHERE id = %s AND user_id = %s AND status = 'pending'{guard} RETURNING *",
                [*updates.values(), action_id, user_id, *([version] if version else [])],
            )
            row = cur.fetchone()
            return dict(row) if row else None


def claim_action(user_id: str, action_id: str, version: str) -> dict | None:
    """Persist approval before dispatch. Only this transition can authorize a call."""
    with get_db_connection() as conn, conn.transaction():
        lock_action_task(conn, user_id, action_id)
        row = conn.execute("""
            UPDATE pending_actions SET status='approved', execution_status='executing',
                decided_at=%s, updated_at=%s
            WHERE user_id=%s AND id=%s AND status='pending' AND updated_at=%s
            RETURNING *
        """, (_now(), _now(), user_id, action_id, version)).fetchone()
        return dict(row) if row else None


def record_outcome(action: dict, outcome: str, result: str) -> dict:
    with get_db_connection() as conn, conn.transaction():
        lock_action_task(conn, action["user_id"], action["id"])
        row = conn.execute("""
            UPDATE pending_actions SET execution_status=%s, result=%s, updated_at=%s
            WHERE id=%s AND user_id=%s AND execution_status='executing' RETURNING *
        """, (outcome, result[:8000], _now(), action["id"], action["user_id"])).fetchone()
        if not row:
            raise RuntimeError("Action is no longer executing")
        settle_task(conn, row)
        return dict(row)


def lock_action_task(conn, user_id, action_id):
    # Match the lock order in cancel_task before touching a proposal.
    conn.execute("""
        SELECT t.id FROM task_runs t JOIN pending_actions a ON a.task_id = t.id AND a.user_id = t.user_id
        WHERE a.user_id=%s AND a.id=%s FOR UPDATE OF t
    """, (user_id, action_id)).fetchone()


def settle_task(conn, action):
    if not action.get("task_id"):
        return
    key = (action["task_id"], action["user_id"])
    conn.execute("SELECT id FROM task_runs WHERE id=%s AND user_id=%s FOR UPDATE", key)
    actions = conn.execute("SELECT status, execution_status FROM pending_actions WHERE task_id=%s AND user_id=%s", key).fetchall()
    if any(a["status"] == "pending" or a["execution_status"] == "executing" for a in actions):
        return
    status = "completed" if all(a["execution_status"] == "verified" for a in actions) else "failed"
    conn.execute("UPDATE task_runs SET status=%s, completed_at=%s, updated_at=%s WHERE id=%s AND user_id=%s AND status='waiting_approval'",
                 (status, _now(), _now(), *key))


def decide_pending_action(user_id: str, action_id: str, decision: str) -> dict | None:
    """Set a terminal decision on a still-pending action."""
    action = get_pending_action(user_id, action_id)
    if not action or action["status"] != "pending":
        return action
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    return update_pending_action(
        user_id, action_id, status=decision, decided_at=_now()
    )


def execute_approved(action: dict) -> str:
    """Run an approved action under the same rails as live tool calls."""
    from harvie.integrations.catalog import CONNECTORS
    from harvie.integrations.composio.directory import known_toolkit
    from harvie.integrations.composio.session import session_manager
    from harvie.core.identity import get_request_user_id

    app = action["app"]
    tool = action["tool"]
    arguments = action.get("arguments") or {}
    if app in CONNECTORS:
        if tool not in CONNECTORS[app]["tools"]:
            return f"Rejected: {tool} is not an allowlisted {app} action."
    else:
        if not known_toolkit(app):
            return f"Rejected: {app} is not an app Harvie can connect."
        if not tool.startswith(f"{app.upper()}_"):
            return f"Rejected: {tool} does not belong to {app}."
    if action.get("execution_status") != "executing" or action.get("user_id") != get_request_user_id():
        return "Rejected: approval required."
    return session_manager.execute(app, tool, arguments, account=action.get("account"), _approved=True)


def classify_outcome(result: str) -> str:
    """An accepted request or an empty response does not prove completion."""
    if result.startswith(("Rejected:", "Error")):
        return "failed"
    try:
        value = json.loads(result)
    except (TypeError, ValueError):
        return "unknown"
    if not isinstance(value, dict):
        return "unknown"
    if value.get("error") or any(value.get(k) is False for k in ("ok", "success", "successful")):
        return "failed"
    state = str(value.get("status", "")).lower()
    if state in ("failed", "error", "rejected"):
        return "failed"
    if state in ("accepted", "pending", "queued", "processing", "partial") or value.get("partial"):
        return "unknown"
    receipt = any(value.get(k) for k in ("id", "message_id", "event_id", "documentId", "ts", "receipt"))
    return "verified" if receipt or state in ("completed", "sent", "deleted", "succeeded") else "unknown"
