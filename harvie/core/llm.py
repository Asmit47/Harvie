import logging
import os
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from httpx import Client
from langchain_core.messages import AIMessage
from langsmith import trace, tracing_context

from harvie.core.config import settings
from harvie.core.identity import get_request_user_id
from harvie.core.llm_keys import KeyStorageError, SavedKey, find_key, read_key, record_status
from harvie.core.llm_providers import (
    AppModelError,
    ProviderKeyError,
    build_app_model,
    build_personal_model,
    classify_provider_error,
    configured_fallback_provider,
    model_failure,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")
_provider_request: ContextVar[bool] = ContextVar("harvie_llm_provider_request", default=False)
_RATE_LIMIT_ATTEMPTS = 3
_RATE_LIMIT_WAIT_BUDGET = 3.0  # seconds per provider, across retries


class _ProviderLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Some SDKs log request options or response headers in debug mode.
        return not _provider_request.get()


for _sdk_logger in (
    "groq._base_client", "openai._base_client", "google_genai._api_client",
    "httpx", "httpcore.http11", "httpcore.http2",
):
    logging.getLogger(_sdk_logger).addFilter(_ProviderLogFilter())


def _build_fallback_llm():
    return build_app_model(configured_fallback_provider())


def _note_llm_fallback(primary: str, fallback: str, failure: AppModelError) -> None:
    """Log a model switch and tag the active LangSmith run. Never include secrets."""
    from harvie.core.tracing import annotate_current_run

    logger.warning("LLM fallback from %s to %s (%s)", primary, fallback, failure.status)
    annotate_current_run(llm_fallback_used=True)


@contextmanager
def _private_provider_request():
    token = _provider_request.set(True)
    try:
        with tracing_context(enabled=False):
            yield
    finally:
        _provider_request.reset(token)


def _invoke_model(operation: Callable[[], T]) -> T:
    """Retry the same completion, using the existing tool results as input."""
    remaining_wait = _RATE_LIMIT_WAIT_BUDGET
    for attempt in range(_RATE_LIMIT_ATTEMPTS):
        try:
            return operation()
        except Exception as exc:
            failure = model_failure(exc)
        if not failure.retryable or attempt == _RATE_LIMIT_ATTEMPTS - 1:
            break
        delay = failure.retry_after if failure.retry_after is not None else 0.5 * 2**attempt
        if delay > remaining_wait:
            break
        time.sleep(delay)
        remaining_wait -= delay
    raise AppModelError(failure.status)


def personal_call(provider: str, operation: Callable[[], T]) -> T:
    """Never let an SDK exception (which can echo a key) escape or be traced."""
    try:
        with _private_provider_request():
            return operation()
    except ProviderKeyError:
        raise
    except Exception as exc:
        status = classify_provider_error(exc)
        detail = {
            "timeout": "Your model provider took too long to respond. Try again.",
            "unavailable": "Your model provider is temporarily unavailable. Try again later.",
        }.get(model_failure(exc).status, "")
    raise ProviderKeyError(provider, status, detail=detail)


class _LazyInvocation:
    """Cache only the operation (e.g. tool definitions), never a bound personal client."""

    def __init__(self, parent: "_LazyLLM", bind: Callable[[Any, str], Any]):
        self._parent = parent
        self._bind = bind

    def invoke(self, input, config=None, **kwargs):
        return self._parent._invoke(self._bind, input, config, **kwargs)


class _LazyLLM:
    def __init__(
        self,
        builder: Callable[[], Any],
        fallback_builder: Callable[[], Any] | None = None,
        *,
        provider: str | None = None,
        quick: bool = False,
    ):
        self._builder = builder
        self._fallback_builder = fallback_builder
        self._provider = provider
        self._quick = quick
        self._client = None
        self._fallback_client = None

    def _get_client(self):
        if self._client is None:
            self._client = self._builder()
        return self._client

    def _get_fallback_client(self):
        if self._fallback_client is None:
            self._fallback_client = self._fallback_builder()
        return self._fallback_client

    def bind_tools(self, tools):
        return _LazyInvocation(self, lambda client, provider: client.bind_tools(tools))

    def with_structured_output(self, schema, **kwargs):
        def bind(client: Any, provider: str):
            options = dict(kwargs)
            if provider not in ("", "groq", "gemini", "openai"):
                options.setdefault("method", "function_calling")
            return client.with_structured_output(schema, **options)

        return _LazyInvocation(self, bind)

    def _invoke_personal(
        self, user_id: str, saved: SavedKey, bind: Callable[[Any, str], Any],
        input: Any, *, quick: bool, **kwargs: Any,
    ) -> Any:
        def call() -> Any:
            try:
                key, model, base_url = read_key(user_id, saved)
            except KeyStorageError as exc:
                raise ProviderKeyError(saved.provider, "error", detail=str(exc)) from None
            client = build_personal_model(
                saved.provider, key.get_secret_value(), quick=quick, model=model, base_url=base_url,
            )
            # Explicitly drop LangGraph's inherited callbacks, including its
            # LangSmith tracer, which could see the original SDK exception.
            runnable = bind(client, saved.provider)
            return _invoke_model(lambda: runnable.invoke(input, {"callbacks": []}, **kwargs))

        try:
            result = personal_call(saved.provider, call)
        except ProviderKeyError as exc:
            record_status(user_id, saved, exc.status)
            raise
        record_status(user_id, saved, "valid")
        return result

    def _invoke_app(self, get_client, provider, bind, input, config, **kwargs):
        # Trace the sanitized boundary, outside the SDK and its error callbacks.
        with trace("harvie:model", run_type="llm", inputs={"input": input}, metadata={"provider": provider}) as run:
            with _private_provider_request():
                try:
                    client = get_client()
                except Exception as exc:
                    status = model_failure(exc).status
                    failure = "configuration" if status == "error" else status
                else:
                    isolated_config = {**(config or {}), "callbacks": []}
                    result = _invoke_model(lambda: bind(client, provider).invoke(input, isolated_config, **kwargs))
                    if run is not None:
                        outputs = {"output": result}
                        if isinstance(result, AIMessage) and result.usage_metadata:
                            outputs["usage_metadata"] = result.usage_metadata
                        run.end(outputs=outputs)
                    return result
            raise AppModelError(failure)

    def _invoke(self, bind, input, config, **kwargs):
        user_id = get_request_user_id()
        if user_id and self._provider:
            saved = find_key(user_id, self._provider, prefer_selected=True)
            if saved:
                # Never silently change credentials or provider on a BYOK error.
                return self._invoke_personal(user_id, saved, bind, input, quick=self._quick, **kwargs)

        provider = self._provider or ""
        try:
            return self._invoke_app(self._get_client, provider, bind, input, config, **kwargs)
        except AppModelError as exc:
            fallback_provider = configured_fallback_provider()
            if self._fallback_builder is None or fallback_provider is None or exc.status == "error":
                raise
            primary_error = exc

        if user_id and self._provider:
            fallback_key = find_key(user_id, fallback_provider)
            if fallback_key:
                _note_llm_fallback(provider, fallback_provider, primary_error)
                return self._invoke_personal(user_id, fallback_key, bind, input, quick=False, **kwargs)

        _note_llm_fallback(provider, fallback_provider, primary_error)
        try:
            return self._invoke_app(self._get_fallback_client, fallback_provider, bind, input, config, **kwargs)
        except AppModelError as exc:
            fallback_error = exc
        if fallback_error.status == primary_error.status == "quota_exceeded":
            raise AppModelError("free_usage_limit")
        if fallback_error.status in ("quota_exceeded", "configuration") and primary_error.status != "quota_exceeded":
            raise primary_error
        raise fallback_error

    def invoke(self, input, config=None, **kwargs):
        return self._invoke(lambda client, provider: client, input, config, **kwargs)


def check_groq_api_key() -> None:
    """Validate the primary Groq key once at startup. Never raises and never logs the key."""
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return
    if not settings.GROQ_API_KEY:
        logger.error("Groq API key missing")
        return
    try:
        with _private_provider_request(), Client(follow_redirects=False, trust_env=False, timeout=8) as client:
            response = client.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}", "User-Agent": "harvie/0.1"},
            )
    except Exception as exc:
        logger.warning("Groq startup check failed (%s)", type(exc).__name__)
        return
    if response.status_code in (401, 403):
        logger.error("Groq API key rejected")
    elif not response.is_success:
        logger.warning("Groq startup check failed (HTTP %s)", response.status_code)


chat_llm = _LazyLLM(lambda: build_app_model("groq"), _build_fallback_llm, provider="groq")
quick_llm = _LazyLLM(lambda: build_app_model("groq", quick=True), _build_fallback_llm, provider="groq", quick=True)
fallback_llm = _LazyLLM(_build_fallback_llm, provider=configured_fallback_provider())

# Keep the original import path for chat generation and tool binding.
llm = chat_llm
