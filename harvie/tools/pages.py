"""Small tool messages and short-lived, owner-scoped continuations."""
import json
import uuid

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from harvie.core.budget import clip, count
from harvie.core.config import settings
from harvie.core.db import get_db_connection


def _page(payload: str, ref: str, offset: int) -> str:
    if offset < 0 or offset >= len(payload):
        return '{"ok":false,"error":"Invalid offset"}'
    budget = settings.TOOL_RESULT_TOKENS
    size = max(1, budget - 128)
    while size > 0:
        text = clip(payload[offset:offset + size * 6], size)
        end = offset + len(text)
        data = {"ref": ref, "offset": offset, "partial": True, "text": text,
                "next_offset": end if end < len(payload) else None}
        message = json.dumps(data, ensure_ascii=False)
        if text and count(message) <= budget:
            return message
        size //= 2
    return '{"ok":false,"error":"Result budget too small"}'


def bounded_result(payload: str, config: RunnableConfig) -> tuple[str, str | None]:
    if count(payload) <= settings.TOOL_RESULT_TOKENS:
        return payload, None
    thread = config.get("configurable", {}).get("thread_id")
    uid = settings.HARVIE_USER_ID
    if not thread or not uid or len(payload) > 1_000_000:
        return '{"ok":false,"partial":true,"error":"Request a smaller result page or narrower search."}', None
    ref = uuid.uuid4().hex
    with get_db_connection() as conn:
        conn.execute("DELETE FROM tool_pages WHERE expires_at <= now()")
        conn.execute("""INSERT INTO tool_pages VALUES (%s,%s,%s,%s,now() + interval '1 hour')""",
                     (ref, uid, thread, payload))
    return _page(payload, ref, 0), ref


@tool
def read_tool_page(ref: str, offset: int, config: RunnableConfig) -> str:
    """Read more of an earlier partial result. Use its ref and next_offset. Null ends the result."""
    thread = config.get("configurable", {}).get("thread_id")
    with get_db_connection() as conn:
        row = conn.execute("""SELECT payload FROM tool_pages WHERE ref=%s AND user_id=%s
                           AND thread_id=%s AND expires_at > now()""",
                           (ref, settings.HARVIE_USER_ID, thread)).fetchone()
    if not row:
        return '{"ok":false,"error":"Page unavailable. Restart the lookup and discard partial totals."}'
    return _page(row["payload"], ref, offset)
