import logging
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langsmith import tracing_context
from pydantic import SecretStr

from harvie.core.config import settings
from harvie.core.identity import get_request_user_id
from harvie.core.llm_keys import KeyStorageError, SavedKey, find_key, read_key, record_status
from harvie.core.llm_providers import ProviderKeyError, build_personal_model, classify_provider_error

logger = logging.getLogger(__name__)
T = TypeVar("T")
_personal_request: ContextVar[bool] = ContextVar("harvie_personal_llm_request", default=False)


class _PersonalProviderLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Some SDKs log request options or response headers in debug mode.
        return not _personal_request.get()


for _sdk_logger in ("groq._base_client", "openai._base_client", "google_genai._api_client"):
    logging.getLogger(_sdk_logger).addFilter(_PersonalProviderLogFilter())


def _build_chat_llm() -> ChatGroq:
    if not settings.GROQ_API_KEY:
        raise EnvironmentError("GROQ_API_KEY is not set. Check your .env file.")
    if not settings.GROQ_LLM_MODEL:
        raise EnvironmentError("GROQ_LLM_MODEL is not set. Check your .env file.")
    return ChatGroq(
        model=settings.GROQ_LLM_MODEL,
        temperature=0.2,
        timeout=25,
        max_retries=0,
        max_tokens=4096,
        api_key=SecretStr(settings.GROQ_API_KEY),
    )


def _build_fallback_llm() -> ChatGoogleGenerativeAI:
    if not settings.GOOGLE_API_KEY:
        raise EnvironmentError("GOOGLE_API_KEY is not set. Check your .env file.")
    if not settings.GOOGLE_LLM_MODEL:
        raise EnvironmentError(
            "GOOGLE_LLM_MODEL is not set. Check your .env file."
        )
    return ChatGoogleGenerativeAI(
        model=settings.GOOGLE_LLM_MODEL,
        temperature=0.2,
        timeout=25,
        max_retries=0,
        max_tokens=4096,
        api_key=SecretStr(settings.GOOGLE_API_KEY),
    )


def _build_quick_llm() -> ChatGroq:
    """Light tier for turns Jev marks as quick: fast and cheap on the same key."""
    if not settings.GROQ_API_KEY:
        raise EnvironmentError("GROQ_API_KEY is not set. Check your .env file.")
    return ChatGroq(
        model=settings.GROQ_QUICK_LLM_MODEL,
        temperature=0.2,
        timeout=25,
        max_retries=0,
        max_tokens=2048,
        api_key=SecretStr(settings.GROQ_API_KEY),
    )


def _model_label(model) -> str:
    for attr in ("model_name", "model"):
        value = getattr(model, attr, None)
        if isinstance(value, str) and value:
            return value
    return type(model).__name__


def _note_llm_fallback(primary, fallback: str, exc: BaseException) -> None:
    """Log a model switch and tag the active LangSmith run. Never include secrets."""
    logger.warning(
        "LLM fallback: primary %s failed (%s); using %s",
        _model_label(primary),
        type(exc).__name__,
        fallback,
    )
    try:
        from harvie.core.tracing import annotate_current_run
        annotate_current_run(llm_fallback_used=True)
    except Exception:
        logger.debug("Could not mark LangSmith fallback metadata", exc_info=True)


def personal_call(provider: str, operation: Callable[[], T]) -> T:
    """Never let an SDK exception (which can echo a key) escape or be traced."""
    token = _personal_request.set(True)
    try:
        with tracing_context(enabled=False):
            return operation()
    except ProviderKeyError:
        raise
    except Exception as exc:
        status = classify_provider_error(exc)
    finally:
        _personal_request.reset(token)
    raise ProviderKeyError(provider, status)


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
        if self._fallback_client is None and self._fallback_builder is not None:
            try:
                self._fallback_client = self._fallback_builder()
            except Exception:
                pass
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
            client: BaseChatModel = build_personal_model(
                saved.provider, key.get_secret_value(), quick=quick, model=model, base_url=base_url,
            )
            # Explicitly drop LangGraph's inherited callbacks, including its
            # LangSmith tracer, which could see the original SDK exception.
            return bind(client, saved.provider).invoke(input, {"callbacks": []}, **kwargs)

        try:
            result = personal_call(saved.provider, call)
        except ProviderKeyError as exc:
            record_status(user_id, saved, exc.status)
            raise
        record_status(user_id, saved, "valid")
        return result

    def _invoke(self, bind, input, config, **kwargs):
        user_id = get_request_user_id()
        if user_id and self._provider:
            saved = find_key(user_id, self._provider, prefer_selected=True)
            if saved:
                # Never silently change credentials or provider on a BYOK error.
                return self._invoke_personal(user_id, saved, bind, input, quick=self._quick, **kwargs)

        primary = None
        try:
            primary = self._get_client()
            return bind(primary, self._provider or "").invoke(input, config, **kwargs)
        except Exception as exc:
            if self._fallback_builder is None:
                raise
            primary_error = exc
        # Run the fallback outside the exception handler so the primary SDK
        # error isn't chained into a personal-provider error.
        if user_id and self._provider:
            fallback_key = find_key(user_id, "gemini")
            if fallback_key:
                _note_llm_fallback(primary, "Gemini", primary_error)
                return self._invoke_personal(user_id, fallback_key, bind, input, quick=False, **kwargs)
        fallback = self._get_fallback_client()
        if fallback is None:
            raise primary_error
        _note_llm_fallback(primary, _model_label(fallback), primary_error)
        return bind(fallback, "gemini").invoke(input, config, **kwargs)

    def invoke(self, input, config=None, **kwargs):
        return self._invoke(lambda client, provider: client, input, config, **kwargs)


def check_groq_api_key() -> None:
    """Validate the primary Groq key once at startup. Never raises and never logs the key."""
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return
    if not settings.GROQ_API_KEY:
        logger.error("Groq API key invalid - running on Gemini fallback")
        return
    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/models",
        headers={
            "Authorization": f"Bearer {settings.GROQ_API_KEY}",
            "Accept": "application/json",
            "User-Agent": "harvie/0.1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            status = getattr(response, "status", 200)
            if status in (401, 403):
                logger.error("Groq API key invalid - running on Gemini fallback")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            logger.error("Groq API key invalid - running on Gemini fallback")
        else:
            logger.warning("Groq startup check failed (%s)", type(exc).__name__)
    except Exception as exc:
        logger.warning("Groq startup check failed (%s)", type(exc).__name__)


chat_llm = _LazyLLM(_build_chat_llm, _build_fallback_llm, provider="groq")
quick_llm = _LazyLLM(_build_quick_llm, _build_fallback_llm, provider="groq", quick=True)
fallback_llm = _LazyLLM(_build_fallback_llm, provider="gemini")

# Keep the original import path for chat generation and tool binding.
llm = chat_llm
