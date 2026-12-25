"""Provider catalog, model parameters and safe error mapping."""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import isfinite
from typing import Literal
from urllib.parse import urlsplit

from groq import APIConnectionError as GroqConnectionError, APITimeoutError as GroqTimeoutError
from httpx import AsyncClient, Client, Headers, TimeoutException, TransportError
from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from openai import APIConnectionError as OpenAIConnectionError, APITimeoutError as OpenAITimeoutError
from pydantic import SecretStr

from harvie.core.config import settings

ProbeStatus = Literal["valid", "invalid_key", "quota_exceeded", "error"]
FailureStatus = Literal["invalid_key", "quota_exceeded", "timeout", "unavailable", "configuration", "error"]

FREE_USAGE_LIMIT_MESSAGE = (
    "Harvie’s free AI usage limit has been reached. "
    "Try again later or connect your own API key to continue."
)
REQUESTY_USER_DATA_DISABLED = (
    "Harvie has disabled user data for Requesty’s NVIDIA models because NVIDIA may retain prompts and use them for training."
)


@dataclass(frozen=True)
class Provider:
    label: str
    model: str = ""
    base_url: str = ""


PROVIDERS = {
    # The Groq SDK adds /openai/v1 to the endpoint path.
    "groq": Provider("Groq", base_url="https://api.groq.com"),
    "cloudflare": Provider("Cloudflare Workers AI", "@cf/zai-org/glm-4.7-flash"),
    "requesty": Provider("Requesty", "nvidia/nemotron-3.5-lightning-30b-a3b", "https://router.requesty.ai/v1"),
    "gemini": Provider("Google Gemini", base_url="https://generativelanguage.googleapis.com"),
    "openai": Provider("OpenAI", "gpt-4.1-mini", "https://api.openai.com/v1"),
    "anthropic": Provider("Anthropic", "claude-sonnet-4-6", "https://api.anthropic.com/v1"),
    "openrouter": Provider("OpenRouter", "openai/gpt-4.1-mini", "https://openrouter.ai/api/v1"),
    "deepseek": Provider("DeepSeek", "deepseek-chat", "https://api.deepseek.com/v1"),
    "xai": Provider("xAI", "grok-4-1-fast-non-reasoning", "https://api.x.ai/v1"),
    "mistral": Provider("Mistral", "mistral-small-latest", "https://api.mistral.ai/v1"),
    "custom": Provider("Custom provider"),
}


def custom_base_urls() -> list[str]:
    """Only operator-trusted HTTPS endpoints can receive keys or prompts."""
    allowed = []
    for value in settings.HARVIE_CUSTOM_LLM_BASE_URLS.split(","):
        url = value.strip().rstrip("/")
        if not url or any(not 33 <= ord(char) <= 126 or char in "\\?#" for char in url):
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme == "https" and parts.hostname and parts.username is None and parts.port in (None, 443):
                allowed.append(url)
        except ValueError:
            continue
    return list(dict.fromkeys(allowed))


def configured_fallback_provider() -> str | None:
    provider = settings.HARVIE_FALLBACK_PROVIDER
    return provider if provider in PROVIDERS and provider != "custom" else None


def app_route(*, quick: bool = False) -> dict[str, str]:
    """Ordered provider IDs and optional model overrides for a Jev tier."""
    secondary = settings.HARVIE_DEEP_FALLBACK_PROVIDER
    candidates = [(settings.HARVIE_QUICK_PROVIDER, settings.HARVIE_QUICK_MODEL)] if quick else [
        (settings.HARVIE_PRIMARY_PROVIDER, settings.HARVIE_PRIMARY_MODEL),
        (secondary, settings.HARVIE_DEEP_FALLBACK_MODEL or (
            settings.GROQ_QUICK_LLM_MODEL if secondary == "groq" else ""
        )),
    ]
    candidates.append((settings.HARVIE_FALLBACK_PROVIDER, settings.HARVIE_FALLBACK_MODEL))
    route: dict[str, str] = {}
    for provider, model in candidates:
        if provider in PROVIDERS and provider != "custom" and not requesty_user_data_disabled(provider, model):
            route.setdefault(provider, model)
    return route


def _provider_endpoint(provider: str) -> str:
    if provider == "cloudflare":
        account_id = settings.CLOUDFLARE_ACCOUNT_ID
        if not re.fullmatch(r"[a-fA-F0-9]{32}", account_id):
            return ""
        return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
    return PROVIDERS[provider].base_url


def default_key(provider: str) -> str:
    if provider == "groq":
        return settings.GROQ_API_KEY
    if provider == "cloudflare" and not _provider_endpoint(provider):
        return ""
    if provider == configured_fallback_provider() and settings.HARVIE_FALLBACK_API_KEY:
        return settings.HARVIE_FALLBACK_API_KEY
    return {
        "cloudflare": settings.CLOUDFLARE_API_TOKEN,
        "requesty": settings.REQUESTY_API_KEY,
        "gemini": settings.GOOGLE_API_KEY,
    }.get(provider, "")


def model_for(provider: str, *, quick: bool = False) -> str:
    if provider == "groq":
        return settings.GROQ_QUICK_LLM_MODEL if quick else settings.GROQ_LLM_MODEL
    if provider == "gemini":
        return settings.GOOGLE_LLM_MODEL
    return PROVIDERS[provider].model


def requesty_user_data_disabled(provider: str, model: str = "") -> bool:
    if provider != "requesty" or settings.HARVIE_ALLOW_REQUESTY_NVIDIA_USER_DATA:
        return False
    # Managed Nemotron IDs can also route to NVIDIA. A different pinned host
    # remains configurable under that host's own data terms.
    return (model or model_for(provider)).strip().lower().startswith(("nvidia/", "nemotron-"))


class ProviderKeyError(Exception):
    """Safe to show in chat or store on a failed task. Never wraps a provider body."""

    def __init__(self, provider: str, status: ProbeStatus, *, detail: str = ""):
        self.provider = provider
        self.status = status
        label = PROVIDERS[provider].label
        message = {
            "valid": f"{label} authenticated successfully.",
            "invalid_key": f"{label} rejected your API key. Replace or remove it in Settings → API Keys.",
            "quota_exceeded": f"{label} reported a quota or rate limit. Check your provider balance or try again later.",
            "error": f"{label} couldn't complete the request. Check your connection in Settings → API Keys.",
        }[status]
        super().__init__(detail or message)


class AppModelError(Exception):
    """A model failure with only Harvie-controlled text and status."""

    def __init__(self, status: FailureStatus | Literal["free_usage_limit"], *, retry_after: float | None = None):
        self.status = status
        self.retry_after = retry_after
        super().__init__({
            "free_usage_limit": FREE_USAGE_LIMIT_MESSAGE,
            "invalid_key": "Harvie’s model provider rejected its API key.",
            "quota_exceeded": "A Harvie model provider reached its usage limit. Try again later.",
            "timeout": "Harvie’s model provider took too long to respond. Try again.",
            "unavailable": "Harvie’s model provider is temporarily unavailable. Try again later.",
            "configuration": "Harvie’s model provider configuration needs attention.",
            "error": "Harvie couldn't reply just now. Your message is saved; try again.",
        }[status])


@dataclass(frozen=True)
class ModelFailure:
    status: FailureStatus
    retryable: bool = False
    retry_after: float | None = None


def _retry_after(response) -> float | None:
    value = Headers(getattr(response, "headers", None)).get("retry-after")
    if not value:
        return None
    try:
        seconds = float(value)
        return seconds if isfinite(seconds) and seconds >= 0 else None
    except ValueError:
        try:
            expires = parsedate_to_datetime(value)
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            return max(0, (expires - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, OverflowError):
            return None


def _model_failure(exc: BaseException) -> ModelFailure | None:
    if isinstance(exc, AppModelError):
        return ModelFailure("quota_exceeded" if exc.status == "free_usage_limit" else exc.status)
    response = getattr(exc, "response", None)
    code = getattr(exc, "code", None)
    status = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
    if not isinstance(status, int):
        status = code if isinstance(code, int) else 0  # google-genai
    reason = getattr(exc, "status", None)
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        body = body.get("error", body)
        if isinstance(body, dict):
            code = body.get("code") or body.get("type") or code
    if status == 402 or code in ("insufficient_quota", "billing_hard_limit_reached"):
        return ModelFailure("quota_exceeded", retry_after=_retry_after(response))
    if status == 429 or reason == "RESOURCE_EXHAUSTED" or code == "rate_limit_exceeded":
        return ModelFailure("quota_exceeded", retryable=True, retry_after=_retry_after(response))
    if status in (401, 403) or reason in ("UNAUTHENTICATED", "PERMISSION_DENIED") or code in (
        "API_KEY_INVALID", "invalid_api_key", "authentication_error",
    ):
        return ModelFailure("invalid_key")
    # Gemini also returns HTTP 400 for malformed API keys.
    if status == 400:
        details = getattr(exc, "details", None)
        error = details.get("error", details) if isinstance(details, dict) else None
        entries = error.get("details", []) if isinstance(error, dict) else []
        if isinstance(entries, list) and any(
            isinstance(entry, dict) and entry.get("reason") in ("API_KEY_INVALID", "API_KEY_EXPIRED")
            for entry in entries
        ):
            return ModelFailure("invalid_key")
    if status in (408, 504) or reason == "DEADLINE_EXCEEDED" or isinstance(
        exc, (TimeoutError, TimeoutException, GroqTimeoutError, OpenAITimeoutError),
    ):
        return ModelFailure("timeout")
    if 500 <= status < 600 or reason == "UNAVAILABLE" or isinstance(
        exc, (ConnectionError, TransportError, GroqConnectionError, OpenAIConnectionError),
    ):
        return ModelFailure("unavailable")
    if status == 404:
        return ModelFailure("configuration")
    return None


def model_failure(exc: Exception) -> ModelFailure:
    # LangChain's Gemini wrapper carries the SDK status and headers on its cause.
    current: BaseException | None = exc
    while current is not None:
        failure = _model_failure(current)
        if failure is not None:
            return failure
        current = current.__cause__
    return ModelFailure("error")


def classify_provider_error(exc: Exception) -> ProbeStatus:
    status = model_failure(exc).status
    return status if status in ("invalid_key", "quota_exceeded") else "error"


def build_app_model(provider: str, *, quick: bool = False, model: str = "", synthetic: bool = False) -> BaseChatModel:
    if not (key := default_key(provider)):
        raise AppModelError("configuration")
    model = model or model_for(provider, quick=quick)
    if not model or (not synthetic and requesty_user_data_disabled(provider, model)):
        raise AppModelError("configuration")
    return _build_model(provider, key, model, _provider_endpoint(provider), 25, 2048 if quick else 4096)


def build_personal_model(
    provider: str,
    key: str,
    *,
    quick: bool = False,
    probe: bool = False,
    model: str | None = None,
    base_url: str | None = None,
) -> BaseChatModel:
    model = model_for(provider, quick=quick) if model is None else model
    if not probe and requesty_user_data_disabled(provider, model):
        raise ProviderKeyError(provider, "error", detail=REQUESTY_USER_DATA_DISABLED)
    token_limit = 32 if probe else 2048 if quick else 4096
    timeout = 5 if probe else 30
    if provider == "custom" and base_url not in custom_base_urls():
        raise ProviderKeyError(provider, "error", detail="This custom provider endpoint is no longer allowed.")
    endpoint = base_url or _provider_endpoint(provider)
    if not endpoint:
        raise ProviderKeyError(provider, "error", detail="Harvie needs a Cloudflare account ID to use this API token.")
    return _build_model(provider, key, model, endpoint, timeout, token_limit)


def _build_model(provider: str, key: str, model: str, endpoint: str, timeout: int, token_limit: int) -> BaseChatModel:
    secret = SecretStr(key)
    if provider == "gemini":
        return ChatGoogleGenerativeAI(
            model=model, api_key=secret, vertexai=False, max_tokens=token_limit,
            temperature=0.2, request_timeout=timeout, retries=1, cache=False,
            client_options=endpoint, client_args={"follow_redirects": False, "trust_env": False},
        )

    # Keep each key on its configured origin, without redirects or env proxies.
    sync_http = Client(follow_redirects=False, trust_env=False)
    async_http = AsyncClient(follow_redirects=False, trust_env=False)
    if provider == "groq":
        return ChatGroq(
            model=model, api_key=secret, temperature=0.2, max_tokens=token_limit,
            base_url=endpoint, timeout=timeout, max_retries=0, cache=False,
            http_client=sync_http, http_async_client=async_http,
        )
    uses_completion_limit = provider in ("openai", "cloudflare")
    extra_body = {"store": False} if provider == "cloudflare" else None
    if not uses_completion_limit:
        extra_body = {"max_tokens": token_limit}
    return ChatOpenAI(
        model=model, api_key=secret, base_url=endpoint, openai_proxy=None,
        timeout=timeout, max_retries=0, cache=False, use_responses_api=False,
        http_client=sync_http, http_async_client=async_http,
        max_completion_tokens=token_limit if uses_completion_limit else None,
        extra_body=extra_body,
    )
