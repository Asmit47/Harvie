"""Encrypted, user-scoped credentials. Cleartext never reaches SQL."""

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from cryptography.fernet import Fernet, InvalidToken
from psycopg.errors import ForeignKeyViolation
from pydantic import SecretStr
from typing_extensions import TypedDict

from harvie.core.config import settings
from harvie.core.db import get_db_connection
from harvie.core.llm_providers import ProbeStatus

logger = logging.getLogger(__name__)

KeyStatus = ProbeStatus | Literal["untested", "app_default", "not_configured"]


class KeySummary(TypedDict):
    provider: str
    masked_preview: str | None
    updated_at: datetime | None
    status: KeyStatus


class KeyStorageError(Exception):
    pass


@dataclass(frozen=True)
class SavedKey:
    provider: str
    ciphertext: bytes
    status: KeyStatus


def _cipher() -> Fernet:
    try:
        return Fernet(settings.HARVIE_ENCRYPTION_KEY)
    except (ValueError, TypeError):
        raise KeyStorageError(
            "API key storage requires a valid HARVIE_ENCRYPTION_KEY on the backend. "
            "Generate a Fernet key and restart Harvie."
        ) from None


def list_keys(user_id: str) -> list[KeySummary]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT provider, masked_preview, updated_at, status FROM user_llm_keys WHERE user_id = %s",
            (user_id,),
        ).fetchall()
    return cast(list[KeySummary], rows)


def save_key(
    user_id: str,
    provider: str,
    key: SecretStr,
    *,
    model: str | None = None,
    base_url: str | None = None,
) -> KeySummary:
    cipher = _cipher()
    value = key.get_secret_value()
    ciphertext = cipher.encrypt(json.dumps([user_id, provider, value, model, base_url]).encode())
    prefix = "gsk_" if provider == "groq" and value.startswith("gsk_") else ""
    preview = f"{prefix}…{value[-4:]}" if len(value) >= 12 else "••••"
    with get_db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO user_llm_keys (user_id, provider, ciphertext, masked_preview)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, provider) DO UPDATE SET
                ciphertext = EXCLUDED.ciphertext, masked_preview = EXCLUDED.masked_preview,
                status = 'untested', updated_at = NOW()
            RETURNING provider, masked_preview, updated_at, status
            """,
            (user_id, provider, ciphertext, preview),
        ).fetchone()
    return cast(KeySummary, row)


def delete_key(user_id: str, provider: str) -> None:
    with get_db_connection() as conn:
        conn.execute("DELETE FROM user_llm_keys WHERE user_id = %s AND provider = %s", (user_id, provider))


def find_key(user_id: str, provider: str, *, prefer_selected: bool = False) -> SavedKey | None:
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT k.provider, k.ciphertext, k.status
            FROM user_llm_keys k
            LEFT JOIN user_llm_preferences p ON p.user_id = k.user_id AND %s
            WHERE k.user_id = %s AND (k.provider = p.provider OR k.provider = %s)
            ORDER BY (k.provider = p.provider) DESC NULLS LAST
            LIMIT 1
            """,
            (prefer_selected, user_id, provider),
        ).fetchone()
    return SavedKey(**row) if row else None


def read_key(user_id: str, saved: SavedKey) -> tuple[SecretStr, str | None, str | None]:
    try:
        owner, provider, key, model, base_url = json.loads(_cipher().decrypt(saved.ciphertext))
        if (owner, provider) != (user_id, saved.provider):
            raise InvalidToken
    except (InvalidToken, ValueError):
        raise KeyStorageError(
            "Harvie can't decrypt this API key. Restore the original HARVIE_ENCRYPTION_KEY or replace the saved key."
        ) from None
    return SecretStr(key), model, base_url


def record_status(user_id: str, saved: SavedKey, status: ProbeStatus) -> None:
    if saved.status == status:
        return
    try:
        with get_db_connection() as conn:
            # A slow probe/invocation must not overwrite the status of a replacement key.
            conn.execute(
                """
                UPDATE user_llm_keys SET status = %s
                WHERE user_id = %s AND provider = %s AND ciphertext = %s
                """,
                (status, user_id, saved.provider, saved.ciphertext),
            )
    except Exception as exc:
        logger.warning("Could not save API key status (%s)", type(exc).__name__)


def selected_provider(user_id: str) -> str | None:
    with get_db_connection() as conn:
        row = conn.execute("SELECT provider FROM user_llm_preferences WHERE user_id = %s", (user_id,)).fetchone()
    return row["provider"] if row else None


def select_provider(user_id: str, provider: str | None) -> bool:
    with get_db_connection() as conn:
        if provider is None:
            conn.execute("DELETE FROM user_llm_preferences WHERE user_id = %s", (user_id,))
        else:
            try:
                conn.execute(
                    """
                    INSERT INTO user_llm_preferences (user_id, provider) VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET provider = EXCLUDED.provider
                    """,
                    (user_id, provider),
                )
            except ForeignKeyViolation:
                return False
    return True
