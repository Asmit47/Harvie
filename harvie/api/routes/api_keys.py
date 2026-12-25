"""Authenticated BYOK endpoints. Responses never serialize a credential."""

import re
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, SecretStr

from harvie.core import llm_keys
from harvie.core.identity import get_request_user_id
from harvie.core.llm import personal_call
from harvie.core.llm_keys import KeyStorageError, KeySummary
from harvie.core.llm_providers import (
    PROVIDERS,
    REQUESTY_USER_DATA_DISABLED,
    ProbeStatus,
    ProviderKeyError,
    app_route,
    build_personal_model,
    configured_fallback_provider,
    custom_base_urls,
    default_key,
    requesty_user_data_disabled,
)


class PrivateRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                response = await handler(request)
            except RequestValidationError:
                # FastAPI's default 422 response echoes invalid input (even malformed JSON).
                response = JSONResponse({"detail": "Invalid API key settings request."}, status_code=422)
            except KeyStorageError as exc:
                response = JSONResponse({"detail": str(exc)}, status_code=503)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
            response.headers["Cache-Control"] = "no-store"
            return response

        return route


router = APIRouter(prefix="/settings", route_class=PrivateRoute)


class KeyInput(BaseModel):
    key: SecretStr
    model: str | None = None
    base_url: str | None = None


class PreferenceInput(BaseModel):
    provider: str | None


class ProbeResult(BaseModel):
    provider: str
    status: ProbeStatus


class ProviderOptions(BaseModel):
    providers: dict[str, str]
    selected_provider: str | None
    fallback_provider: str | None
    primary_route: list[str]
    quick_route: list[str]
    personal_provider_blocks: dict[str, str]
    custom_base_urls: list[str]


def _require_user() -> str:
    user_id = get_request_user_id()
    if not user_id:
        raise HTTPException(401, "Authentication required.")
    return user_id


def _require_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown model provider.")


def _key_input(provider: str, request: KeyInput) -> tuple[SecretStr, str | None, str | None]:
    key = request.key.get_secret_value().strip()
    if not re.fullmatch(r"[!-~]{1,2048}", key):
        raise HTTPException(422, "Enter an API key without spaces or line breaks.")
    if provider != "custom":
        return SecretStr(key), None, None
    if request.base_url not in custom_base_urls():
        raise HTTPException(422, "Choose an allowed custom HTTPS base URL.")
    model = (request.model or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}", model):
        raise HTTPException(422, "Enter the provider's model ID.")
    return SecretStr(key), model, request.base_url


def _default_summary(provider: str) -> KeySummary:
    routed = provider in app_route() or provider in app_route(quick=True)
    return {
        "provider": provider,
        "masked_preview": None,
        "updated_at": None,
        "status": "app_default" if routed and default_key(provider) else "not_configured",
    }


@router.get("/api-keys")
def get_keys() -> list[KeySummary]:
    rows = {row["provider"]: row for row in llm_keys.list_keys(_require_user())}
    return [rows.get(provider) or _default_summary(provider) for provider in PROVIDERS]


@router.put("/api-keys/{provider}")
def put_key(provider: str, request: KeyInput) -> KeySummary:
    user_id = _require_user()
    _require_provider(provider)
    key, model, base_url = _key_input(provider, request)
    return llm_keys.save_key(user_id, provider, key, model=model, base_url=base_url)


@router.delete("/api-keys/{provider}")
def remove_key(provider: str) -> KeySummary:
    user_id = _require_user()
    _require_provider(provider)
    llm_keys.delete_key(user_id, provider)
    return _default_summary(provider)


@router.post("/api-keys/{provider}/test")
def test_key(provider: str, request: KeyInput | None = None) -> ProbeResult:
    """Run one short completion, so billing and model access are actually exercised."""
    user_id = _require_user()
    _require_provider(provider)
    saved = None
    if request is not None:
        key, model, base_url = _key_input(provider, request)
    else:
        saved = llm_keys.find_key(user_id, provider)
        if saved:
            key, model, base_url = llm_keys.read_key(user_id, saved)
        else:
            raise HTTPException(409, "Enter or save an API key to test this provider.")

    def probe() -> None:
        client = build_personal_model(provider, key.get_secret_value(), probe=True, model=model, base_url=base_url)
        client.invoke("Reply with OK.", {"callbacks": []})

    status: ProbeStatus = "valid"
    try:
        personal_call(provider, probe)
    except ProviderKeyError as exc:
        status = exc.status
    if saved:
        llm_keys.record_status(user_id, saved, status)
    return ProbeResult(provider=provider, status=status)


@router.get("/llm")
def get_provider_options() -> ProviderOptions:
    primary_route = list(app_route())
    quick_route = list(app_route(quick=True))
    fallback = configured_fallback_provider()
    return ProviderOptions(
        providers={name: provider.label for name, provider in PROVIDERS.items()},
        selected_provider=llm_keys.selected_provider(_require_user()),
        fallback_provider=fallback if fallback in primary_route or fallback in quick_route else None,
        primary_route=primary_route,
        quick_route=quick_route,
        personal_provider_blocks={"requesty": REQUESTY_USER_DATA_DISABLED} if requesty_user_data_disabled("requesty") else {},
        custom_base_urls=custom_base_urls(),
    )


@router.put("/llm")
def put_provider_preference(request: PreferenceInput) -> PreferenceInput:
    user_id = _require_user()
    if request.provider is not None:
        _require_provider(request.provider)
        if requesty_user_data_disabled(request.provider):
            raise HTTPException(409, REQUESTY_USER_DATA_DISABLED)
    if not llm_keys.select_provider(user_id, request.provider):
        raise HTTPException(409, "Save an API key for this provider before selecting it.")
    return request
