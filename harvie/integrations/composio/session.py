"""Shared Composio Sessions API manager.

One manager owns one Composio SDK object and caches one session per Harvie user.
Providers call this module for session-scoped execution and authorization.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from langsmith import traceable

from harvie.core.config import settings
from harvie.core.identity import get_request_user_id
from harvie.integrations.catalog import cli_name, session_tools
from harvie.integrations.effects import READS, propose

logger = logging.getLogger(__name__)

RETRY_DELAYS_SECONDS = (1, 2, 4)


class IntegrationError(Exception):
    """Base exception for Google Workspace integration failures."""


class ConfigurationError(IntegrationError):
    """Required integration configuration is missing."""


class AuthenticationError(IntegrationError):
    """Composio authentication failed."""


class ConnectionRequiredError(IntegrationError):
    """The requested toolkit is not connected for this user."""

    def __init__(self, toolkit: str, auth_url: str | None = None) -> None:
        self.toolkit = toolkit
        self.auth_url = auth_url
        message = f"{toolkit} account is not connected."
        if auth_url:
            message = f"{message} Open the authorization URL and retry."
        super().__init__(message)


class RateLimitError(IntegrationError):
    """Composio or Google returned a rate limit response."""


class TemporaryServiceError(IntegrationError):
    """A retryable network or service failure occurred."""


@dataclass(frozen=True)
class AuthenticationFlow:
    """Result of starting authentication for a toolkit."""

    toolkit: str
    connected: bool
    authorization_url: str | None = None
    connection_request: Any | None = None


class ComposioSessionManager:
    """Owns Composio initialization, cached sessions, auth, and execution."""

    def __init__(
        self,
        user_id: str | None = None,
        api_key: str | None = None,
        cache_dir: str | None = None,
    ) -> None:
        self.user_id = user_id if user_id is not None else settings.COMPOSIO_USER_ID
        self.api_key = api_key if api_key is not None else settings.COMPOSIO_API_KEY
        self.cache_dir = cache_dir if cache_dir is not None else settings.COMPOSIO_CACHE_DIR
        self._composio: Any | None = None
        self._sessions: dict[str, Any] = {}

    def initialize(self) -> Any:
        """Initialize and return the single Composio SDK object."""
        self.validate_environment()
        if self._composio is not None:
            return self._composio

        os.environ.setdefault("COMPOSIO_CACHE_DIR", self.cache_dir)
        os.environ.setdefault("COMPOSIO_API_KEY", self.api_key)
        Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
        try:
            from composio import Composio
        except Exception as exc:
            raise ConfigurationError(
                "Could not import Composio SDK. Install project requirements."
            ) from exc

        try:
            self._composio = Composio(
                api_key=self.api_key,
                timeout=30,
                max_retries=0,
            )
        except Exception as exc:
            raise self._map_exception(exc) from exc
        return self._composio

    def _resolve_user_id(self, user_id: str | None = None) -> str:
        """Use the authenticated request identity; retain an explicit CLI fallback."""
        uid = user_id or get_request_user_id() or self.user_id
        if not uid:
            raise ConfigurationError("No authenticated Harvie user is available for Composio.")
        return uid

    def get_session(self, user_id: str | None = None) -> Any:
        """Return a cached Composio session for a Harvie user."""
        uid = self._resolve_user_id(user_id)
        if uid in self._sessions:
            return self._sessions[uid]

        composio = self.initialize()
        try:
            session = composio.sessions.create(
                user_id=uid,
                # No toolkit filter: any directory app can be connected. The
                # allowlist below only narrows Harvie's curated connectors.
                tools=session_tools(),
                manage_connections=True,
                sandbox={"enable": False},
                preload={"tools": []},
            )
        except Exception as exc:
            raise self._map_exception(exc) from exc

        self._sessions[uid] = session
        return session

    def is_connected(self, toolkit: str, user_id: str | None = None) -> bool:
        """Return whether a toolkit has an active connection in the session."""
        return self.active_account(toolkit, user_id) is not None

    def active_account(self, toolkit: str, user_id: str | None = None) -> str | None:
        """Return the stable default account ID, or an empty string for no-auth apps."""
        try:
            details = self.get_session(user_id).toolkits(toolkits=[toolkit], is_connected=True)
        except Exception as exc:
            raise self._map_exception(exc) from exc
        for item in getattr(details, "items", []):
            if item.slug != toolkit:
                continue
            if item.is_no_auth:
                return ""
            connection = getattr(item, "connection", None)
            if connection and connection.is_active:
                account = getattr(connection, "connected_account", None)
                return getattr(account, "id", None)
        return None

    def review_account(self, toolkit: str, target: str | None = None) -> str:
        """Resolve the reviewed destination before any external write."""
        active = self.active_account(toolkit)
        if active is None:
            raise ConnectionRequiredError(toolkit=toolkit)
        if target is not None and target != active:
            # Explicit IDs must still be active and belong to the caller.
            uid = self._resolve_user_id()
            accounts = self.initialize().client.connected_accounts
            cursor = None
            for _ in range(20):
                page = accounts.list(user_ids=[uid], toolkit_slugs=[toolkit], statuses=["ACTIVE"], cursor=cursor)
                if any(item.id == target for item in page.items):
                    return target
                cursor = page.next_cursor
                if not cursor:
                    break
            raise AuthenticationError("The reviewed account is no longer available.")
        return active

    def connected_toolkits(self, user_id: str | None = None) -> list[str]:
        """Slugs of every app this user has an active connection for."""
        session = self.get_session(user_id)
        slugs: list[str] = []
        cursor: str | None = None
        try:
            for _ in range(20):
                params: dict[str, Any] = {"is_connected": True}
                if cursor:
                    params["next_cursor"] = cursor
                page = session.toolkits(**params)
                for item in getattr(page, "items", []):
                    connection = getattr(item, "connection", None)
                    if getattr(item, "is_no_auth", False) or (connection and getattr(connection, "is_active", None)):
                        slugs.append(item.slug)
                cursor = getattr(page, "next_cursor", None)
                if not cursor:
                    break
        except Exception as exc:
            raise self._map_exception(exc) from exc
        return slugs

    def expired_toolkits(self, user_id: str | None = None) -> list[str]:
        """Only report explicit expiry; inactive or unfinished flows aren't expired."""
        uid = self._resolve_user_id(user_id)
        try:
            accounts = self.initialize().client.connected_accounts
            cursor = None
            expired: set[str] = set()
            for _ in range(20):
                page = accounts.list(user_ids=[uid], statuses=["EXPIRED"], cursor=cursor)
                expired.update(item.toolkit.slug for item in page.items if item.status == "EXPIRED")
                cursor = page.next_cursor
                if not cursor:
                    break
        except Exception as exc:
            raise self._map_exception(exc) from exc
        return sorted(expired)

    def find_tools(self, toolkit: str, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Search one app's actions and return compact schemas for the model."""
        composio = self.initialize()
        try:
            raw = composio.tools.get_raw_composio_tools(
                toolkits=[toolkit], search=query, limit=limit,
            )
        except Exception as exc:
            raise self._map_exception(exc) from exc
        found = []
        for tool in raw:
            schema = getattr(tool, "input_parameters", None) or {}
            properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
            found.append({
                "slug": tool.slug,
                "description": (getattr(tool, "description", "") or "")[:240],
                "required": list(schema.get("required", [])) if isinstance(schema, dict) else [],
                "parameters": {
                    name: (spec.get("type", "any") if isinstance(spec, dict) else "any")
                    for name, spec in list(properties.items())[:15]
                },
            })
        return found

    def _authorize_raw(self, toolkit: str, user_id: str | None = None) -> Any:
        """Create an authorization request and return the raw ConnectionRequest."""
        uid = self._resolve_user_id(user_id)
        logger.debug("authorize: user_id=%s toolkit=%s", uid, toolkit)
        session = self.get_session(user_id)
        try:
            request = session.authorize(toolkit)
        except Exception as exc:
            raise self._map_exception(exc) from exc
        logger.debug(
            "authorize: redirect_url=%s",
            getattr(request, "redirect_url", None),
        )
        return request

    def authorize(self, toolkit: str, user_id: str | None = None) -> str:
        """Create an authorization request and return its redirect URL."""
        request = self._authorize_raw(toolkit, user_id)
        return str(getattr(request, "redirect_url", ""))

    def start_authentication(
        self, toolkit: str, user_id: str | None = None
    ) -> AuthenticationFlow:
        """Check connection state and start OAuth when the toolkit is disconnected."""
        if self.is_connected(toolkit, user_id):
            return AuthenticationFlow(toolkit=toolkit, connected=True)
        request = self._authorize_raw(toolkit, user_id)
        return AuthenticationFlow(
            toolkit=toolkit,
            connected=False,
            authorization_url=str(getattr(request, "redirect_url", "")),
            connection_request=request,
        )

    def wait_for_connection(
        self, connection_request: Any, timeout: float = 60.0
    ) -> bool:
        """Poll the SDK until the connection becomes active or times out."""
        if connection_request is None:
            return False
        try:
            connection_request.wait_for_connection(timeout=timeout)
            return True
        except Exception as exc:
            logger.info("wait_for_connection: %s", exc)
            return False

    def tools(self, user_id: str | None = None) -> Any:
        """Return provider-wrapped tools for the cached session."""
        return self.get_session(user_id).tools()

    @traceable
    def execute(
        self,
        toolkit: str,
        tool_slug: str,
        arguments: dict[str, Any] | None = None,
        user_id: str | None = None,
        account: str | None = None,
        *,
        _approved: bool = False,
    ) -> str:
        """Execute a session-scoped tool after connection checks and retries."""
        uid = self._resolve_user_id(user_id)
        logger.debug(
            "execute: user_id=%s toolkit=%s tool=%s", uid, toolkit, tool_slug,
        )
        if tool_slug not in READS:
            if not _approved:
                try:
                    selected = self.review_account(toolkit, account)
                except ConnectionRequiredError:
                    raise ConnectionRequiredError(toolkit, self.authorize(toolkit, user_id)) from None
                return propose(uid, toolkit, tool_slug, arguments, selected)
            if account is None:
                raise AuthenticationError("The action has no reviewed account. Propose it again.")
            account = self.review_account(toolkit, account) or None
        elif not self.is_connected(toolkit, user_id):
            auth_url = self.authorize(toolkit, user_id)
            raise ConnectionRequiredError(toolkit=toolkit, auth_url=auth_url)

        def call() -> Any:
            session = self.get_session(user_id)
            return session.execute(
                tool_slug,
                arguments=arguments or {},
                account=account,
            )

        result = self._with_retries(tool_slug, call)
        return self._serialize_result(result)

    def structured_error(self, exc: IntegrationError, toolkit: str) -> str:
        """Return a stable JSON error string for LangChain tools."""
        payload: dict[str, Any] = {
            "ok": False,
            "error": {
                "type": exc.__class__.__name__,
                "toolkit": toolkit,
                "message": str(exc),
            },
        }
        if isinstance(exc, ConnectionRequiredError) and exc.auth_url:
            payload["error"]["authorization_url"] = exc.auth_url
            payload["error"]["command"] = f"python -m harvie auth {cli_name(toolkit)}"
        return json.dumps(payload, indent=2, ensure_ascii=False)

    def validate_environment(self) -> None:
        """Validate required Composio environment settings."""
        missing = []
        if not self.api_key:
            missing.append("COMPOSIO_API_KEY")
        if missing:
            names = ", ".join(missing)
            raise ConfigurationError(f"Missing {names}. Add it to .env.")

    def _with_retries(self, tool_slug: str, call: Callable[[], Any]) -> Any:
        failures = 0
        start = time.monotonic()
        for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
            try:
                result = call()
                logger.info(
                    "composio.execute tool=%s duration=%.2fs success=true retries=%s",
                    tool_slug,
                    time.monotonic() - start,
                    failures,
                )
                return result
            except Exception as exc:
                mapped = self._map_exception(exc)
                if (tool_slug not in READS or not self._is_retryable(mapped)
                        or attempt == len(RETRY_DELAYS_SECONDS)
                        or time.monotonic() - start + RETRY_DELAYS_SECONDS[attempt] >= 30):
                    logger.warning(
                        "composio.execute tool=%s duration=%.2fs success=false retries=%s error=%s",
                        tool_slug,
                        time.monotonic() - start,
                        failures,
                        mapped.__class__.__name__,
                    )
                    raise mapped from exc
                delay = RETRY_DELAYS_SECONDS[attempt]
                failures += 1
                logger.info(
                    "composio.execute tool=%s retry=%s delay=%ss error=%s",
                    tool_slug,
                    failures,
                    delay,
                    mapped.__class__.__name__,
                )
                time.sleep(delay)

    def _is_retryable(self, exc: IntegrationError) -> bool:
        return isinstance(exc, (TemporaryServiceError, RateLimitError))

    def _map_exception(self, exc: Exception) -> IntegrationError:
        if isinstance(exc, IntegrationError):
            return exc

        try:
            from composio import exceptions as composio_exceptions
            from composio_client import (
                APIConnectionError,
                APITimeoutError,
                AuthenticationError as SDKAuthenticationError,
                PermissionDeniedError,
                RateLimitError as SDKRateLimitError,
            )
        except ImportError:
            # Fall through to status/message mapping if the SDK is unavailable.
            pass
        else:
            if isinstance(exc, composio_exceptions.ApiKeyNotProvidedError):
                return ConfigurationError("Missing COMPOSIO_API_KEY. Add it to .env.")
            if isinstance(exc, SDKAuthenticationError):
                return AuthenticationError("Composio authentication failed.")
            if isinstance(exc, PermissionDeniedError):
                return AuthenticationError("Composio permissions are missing or expired.")
            if isinstance(exc, SDKRateLimitError):
                return RateLimitError("Composio rate limit reached. Retry later.")
            if isinstance(exc, APITimeoutError):
                return TemporaryServiceError("Composio request timed out.")
            if isinstance(exc, APIConnectionError):
                return TemporaryServiceError("Temporary Composio connection failure.")
        if isinstance(exc, TimeoutError):
            return TemporaryServiceError("Composio request timed out.")

        status_code = getattr(exc, "status_code", None)
        if status_code == 401 or status_code == 403:
            return AuthenticationError("Composio authentication failed.")
        if status_code == 429:
            return RateLimitError("Composio rate limit reached. Retry later.")
        if isinstance(status_code, int) and status_code >= 500:
            return TemporaryServiceError("Temporary Composio service failure.")

        message = str(exc)
        lowered = message.lower()
        if "timed out" in lowered or "timeout" in lowered or "connection reset" in lowered:
            return TemporaryServiceError("Temporary Composio connection failure.")
        if "not connected" in lowered or "connected account" in lowered:
            return ConnectionRequiredError(toolkit="google")
        return IntegrationError(f"Integration failed: {message}")

    def _serialize_result(self, result: Any) -> str:
        if isinstance(result, str):
            return result
        if hasattr(result, "data") or hasattr(result, "error"):
            error = getattr(result, "error", None)
            if error:
                raise IntegrationError(str(error))
            return json.dumps(getattr(result, "data", result), indent=2, default=str, ensure_ascii=False)
        if hasattr(result, "model_dump"):
            result = result.model_dump()
        elif hasattr(result, "dict"):
            result = result.dict()

        if isinstance(result, dict):
            if result.get("successful") is False or result.get("success") is False:
                error = result.get("error") or "Tool execution failed."
                raise IntegrationError(str(error))
            data = result.get("data", result)
            return json.dumps(data, indent=2, default=str, ensure_ascii=False)
        return json.dumps(result, indent=2, default=str, ensure_ascii=False)


session_manager = ComposioSessionManager()


def run_action(toolkit: str, tool_slug: str, arguments: dict[str, Any] | None = None) -> str:
    """Execute one allowlisted Composio action and return text or a structured error."""
    payload = {key: value for key, value in (arguments or {}).items() if value is not None}
    try:
        return session_manager.execute(toolkit, tool_slug, payload)
    except IntegrationError as exc:
        return session_manager.structured_error(exc, toolkit)
    except Exception as exc:
        logger.exception("integration action failed toolkit=%s tool=%s", toolkit, tool_slug)
        return f"Error calling {tool_slug}: {exc}"
