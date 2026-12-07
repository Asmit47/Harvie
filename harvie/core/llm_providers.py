"""Provider catalog, model parameters and safe error mapping for BYOK."""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from httpx import AsyncClient, Client
from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from harvie.core.config import settings

ProbeStatus = Literal["valid", "invalid_key", "quota_exceeded", "error"]


@dataclass(frozen=True)
class Provider:
    label: str
    model: str = ""
    base_url: str = ""


PROVIDERS = {
    "groq": Provider("Groq", base_url="https://api.groq.com/openai/v1"),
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


def default_key(provider: str) -> str:
    if provider == "groq":
        return settings.GROQ_API_KEY
    if provider == "gemini":
        return settings.GOOGLE_API_KEY
    return ""


def model_for(provider: str, *, quick: bool = False) -> str:
    if provider == "groq":
        return settings.GROQ_QUICK_LLM_MODEL if quick else settings.GROQ_LLM_MODEL
    if provider == "gemini":
        return settings.GOOGLE_LLM_MODEL
    return PROVIDERS[provider].model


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


def classify_provider_error(exc: Exception) -> ProbeStatus:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    code = getattr(exc, "code", None)
    if status is None and isinstance(code, int):  # google-genai
        status = code
    reason = getattr(exc, "status", None)
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        body = body.get("error", body)
        if isinstance(body, dict):
            code = body.get("code") or body.get("type") or code
    if status in (402, 429) or reason == "RESOURCE_EXHAUSTED" or code in (
        "insufficient_quota", "billing_hard_limit_reached", "rate_limit_exceeded",
    ):
        return "quota_exceeded"
    if status in (401, 403) or reason in ("UNAUTHENTICATED", "PERMISSION_DENIED") or code in (
        "API_KEY_INVALID", "invalid_api_key", "authentication_error",
    ):
        return "invalid_key"
    # Gemini also returns HTTP 400 for malformed API keys.
    if status == 400:
        details = getattr(exc, "details", None)
        error = details.get("error", details) if isinstance(details, dict) else None
        entries = error.get("details", []) if isinstance(error, dict) else []
        if isinstance(entries, list) and any(
            isinstance(entry, dict) and entry.get("reason") in ("API_KEY_INVALID", "API_KEY_EXPIRED")
            for entry in entries
        ):
            return "invalid_key"
    return "error"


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
    token_limit = 32 if probe else 2048 if quick else 4096
    timeout = 5 if probe else 30
    secret = SecretStr(key)
    if provider == "custom" and base_url not in custom_base_urls():
        raise ProviderKeyError(provider, "error", detail="This custom provider endpoint is no longer allowed.")
    endpoint = base_url or PROVIDERS[provider].base_url
    if provider == "gemini":
        return ChatGoogleGenerativeAI(
            model=model, api_key=secret, vertexai=False, max_tokens=token_limit,
            temperature=0.2, request_timeout=timeout, retries=1, cache=False,
            client_options=endpoint, client_args={"follow_redirects": False, "trust_env": False},
        )

    # Don't follow redirects or let proxy environment variables change where a
    # user's key is sent. Give each personal client its own cookie jar.
    sync_http = Client(follow_redirects=False, trust_env=False)
    async_http = AsyncClient(follow_redirects=False, trust_env=False)
    if provider == "groq":
        return ChatGroq(
            model=model, api_key=secret, temperature=0.2, max_tokens=token_limit,
            base_url=endpoint, timeout=timeout, max_retries=0, cache=False,
            http_client=sync_http, http_async_client=async_http,
        )
    return ChatOpenAI(
        model=model, api_key=secret, base_url=endpoint, openai_proxy=None,
        timeout=timeout, max_retries=0, cache=False, use_responses_api=False,
        http_client=sync_http, http_async_client=async_http,
        max_completion_tokens=token_limit if provider == "openai" else None,
        extra_body=None if provider == "openai" else {"max_tokens": token_limit},
    )
