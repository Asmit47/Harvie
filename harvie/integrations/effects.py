"""External effect policy at the shared provider boundary, independent of prompts."""
import json
from contextvars import ContextVar

# Unknown operations (including directory apps) require review. Never infer
# safety from a substring in a tool name supplied by the model.
READS = frozenset({
    "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID", "GMAIL_FETCH_EMAILS",
    "GOOGLECALENDAR_EVENTS_LIST", "GOOGLECALENDAR_EVENTS_GET", "GOOGLECALENDAR_FIND_EVENT",
    "GOOGLEDOCS_SEARCH_DOCUMENTS", "GOOGLEDOCS_GET_DOCUMENT_PLAINTEXT",
    "GOOGLEDRIVE_FIND_FILE", "GOOGLEDRIVE_FIND_FOLDER",
    "GOOGLETASKS_LIST_ALL_TASKS", "GOOGLETASKS_LIST_TASK_LISTS",
    "SLACK_LIST_ALL_CHANNELS", "SLACK_SEARCH_MESSAGES",
    "STRIPE_LIST_INVOICES", "STRIPE_GET_INVOICES_INVOICE", "STRIPE_LIST_CUSTOMERS",
})
# Only the trusted graph executor sets this, never model tool arguments.
proposal_scope: ContextVar[tuple[str, str] | None] = ContextVar("proposal_scope", default=None)


def propose(uid, toolkit, slug, arguments, account):
    from harvie.memory.pending_actions import create_pending_action

    scope = proposal_scope.get()
    if not scope or scope[0] != "chat":
        return json.dumps({"ok": False, "effect": "none", "error": "Review required. Propose the action without executing it."})
    action = create_pending_action(
        uid, kind=slug.replace("_", " ").title(), app=toolkit, tool=slug,
        arguments=arguments or {}, source="chat", operation_scope=scope[1], account=account,
    )
    return json.dumps({"ok": False, "effect": "none", "status": action["status"],
                       "action_id": action["id"], "instruction": "Review in Notices. Do not report completion."})
