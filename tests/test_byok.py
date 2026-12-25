import json
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from google.genai.errors import ClientError
from httpx import Client, MockTransport, Response
from langsmith import get_tracing_context
from pydantic import SecretStr

from harvie.api.routes import api_keys
from harvie.core import llm, llm_keys, llm_providers
from harvie.core.config import settings
from harvie.core.db import get_db_connection
from harvie.core.identity import reset_request_user_id, set_request_user_id
from harvie.core.llm_providers import ProviderKeyError, classify_provider_error

KEY = "gsk_fake-only-for-tests0001"
OTHER_KEY = "gsk_fake-only-for-tests0002"


@pytest.fixture(autouse=True)
def encryption(monkeypatch):
    monkeypatch.setattr(settings, "HARVIE_ENCRYPTION_KEY", Fernet.generate_key().decode())


def test_requesty_synthetic_probe_is_available_when_user_data_is_disabled(api_client, monkeypatch):
    monkeypatch.setattr(settings, "REQUESTY_API_KEY", OTHER_KEY)
    monkeypatch.setattr(settings, "HARVIE_ALLOW_REQUESTY_NVIDIA_USER_DATA", False)
    messages = []

    def build(provider, key, *, probe, **kwargs):
        assert (provider, key, probe) == ("requesty", KEY, True)
        return SimpleNamespace(invoke=lambda message, config: messages.append(message))

    monkeypatch.setattr(api_keys, "build_personal_model", build)
    options = api_client.get("/settings/llm").json()
    assert "requesty" not in options["primary_route"] + options["quick_route"]
    assert options["fallback_provider"] is None
    assert "disabled user data" in options["personal_provider_blocks"]["requesty"]
    endpoint = "/settings/api-keys/requesty"
    assert api_client.put(endpoint, json={"key": KEY}).status_code == 200
    assert api_client.post(f"{endpoint}/test").json()["status"] == "valid"
    assert api_client.put("/settings/llm", json={"provider": "requesty"}).status_code == 409
    assert messages == ["Reply with OK."]


def test_key_lifecycle_encryption_and_user_isolation(api_client, as_user, monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "fake-app-default")
    endpoint = "/settings/api-keys/groq"
    saved = api_client.put(endpoint, json={"key": KEY})
    assert saved.status_code == 200
    assert saved.headers["cache-control"] == "no-store"
    payload = saved.json()
    assert set(payload) == {"provider", "masked_preview", "updated_at", "status"}
    assert payload["masked_preview"] == "gsk_…0001"
    assert payload["status"] == "untested"
    assert KEY not in saved.text

    with get_db_connection() as conn:
        row = conn.execute("SELECT ciphertext FROM user_llm_keys WHERE user_id = %s", (as_user,)).fetchone()
    token = row["ciphertext"]
    assert KEY.encode() not in token
    assert KEY.encode() in Fernet(settings.HARVIE_ENCRYPTION_KEY).decrypt(token)

    assert api_client.put("/settings/llm", json={"provider": "groq"}).status_code == 200
    other_user = {"x-harvie-user-id": f"{as_user}-other"}
    assert api_client.put("/settings/llm", json={"provider": "groq"}, headers=other_user).status_code == 409
    assert api_client.post(f"{endpoint}/test", headers=other_user).status_code == 409
    assert api_client.delete(endpoint, headers=other_user).json()["status"] == "app_default"
    assert api_client.get("/settings/api-keys").json()[0]["masked_preview"] == payload["masked_preview"]

    assert api_client.put(endpoint, json={"key": OTHER_KEY}).json()["masked_preview"] == "gsk_…0002"
    assert api_client.get("/settings/llm").json()["selected_provider"] == "groq"
    assert api_client.delete(endpoint).json()["status"] == "app_default"
    assert api_client.get("/settings/llm").json()["selected_provider"] is None


def test_encryption_required_and_invalid_input_does_not_echo_secret(api_client, as_user, monkeypatch):
    monkeypatch.setattr(settings, "HARVIE_ENCRYPTION_KEY", "")
    endpoint = "/settings/api-keys/groq"
    error = api_client.put(endpoint, json={"key": KEY})
    assert error.status_code == 503
    assert "HARVIE_ENCRYPTION_KEY" in error.json()["detail"]
    assert not llm_keys.list_keys(as_user)
    for bad_body in ({"key": [KEY]}, {"key": KEY, "base_url": [KEY]}):
        response = api_client.put(endpoint, json=bad_body)
        assert response.status_code == 422
        assert KEY not in response.text
    malformed = api_client.put(endpoint, content=f'{{"key":"{KEY}"', headers={"Content-Type": "application/json"})
    assert malformed.status_code == 422
    assert KEY not in malformed.text
    assert api_client.get("/settings/api-keys", headers={"x-harvie-proxy-secret": "wrong"}).status_code == 401


@pytest.mark.parametrize(("http_status", "expected"), [(None, "valid"), (401, "invalid_key"), (429, "quota_exceeded"), (502, "error")])
def test_probe_status_and_draft_never_updates_saved_key(api_client, monkeypatch, http_status, expected, caplog):
    class Client:
        def invoke(self, message, config):
            assert message == "Reply with OK."
            assert config["callbacks"] == []
            assert get_tracing_context()["enabled"] is False
            if http_status:
                error = RuntimeError(f"Provider illegally echoed {KEY}")
                error.status_code = http_status
                raise error

    def build(provider, key, *, probe, **kwargs):
        assert provider == "groq" and key in (KEY, OTHER_KEY) and probe
        return Client()

    monkeypatch.setattr(api_keys, "build_personal_model", build)
    endpoint = "/settings/api-keys/groq"
    api_client.put(endpoint, json={"key": KEY})
    assert api_client.post(f"{endpoint}/test", json={"key": OTHER_KEY}).json()["status"] == expected
    assert api_client.get("/settings/api-keys").json()[0]["status"] == "untested"
    response = api_client.post(f"{endpoint}/test")
    assert response.json() == {"provider": "groq", "status": expected}
    assert KEY not in response.text and KEY not in caplog.text
    assert api_client.get("/settings/api-keys").json()[0]["status"] == expected


def test_gemini_expired_keys_are_classified_as_invalid():
    response = {"error": {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_EXPIRED"}]}}
    assert classify_provider_error(ClientError(400, response)) == "invalid_key"


def test_stale_probe_cannot_update_a_replaced_key(as_user):
    llm_keys.save_key(as_user, "groq", SecretStr(KEY))
    saved = llm_keys.find_key(as_user, "groq")
    assert saved is not None
    llm_keys.save_key(as_user, "groq", SecretStr(OTHER_KEY))
    llm_keys.record_status(as_user, saved, "invalid_key")
    assert llm_keys.list_keys(as_user)[0]["status"] == "untested"


def test_custom_host_allowlist_used_in_probe_and_persistence(api_client, as_user, monkeypatch):
    monkeypatch.setattr(settings, "HARVIE_CUSTOM_LLM_BASE_URLS", "http://bad.test/v1, https://trusted.test/v1/")
    endpoint = "/settings/api-keys/custom"
    invalid = {"key": KEY, "model": "org/model", "base_url": "https://unapproved.test/v1"}
    assert api_client.put(endpoint, json=invalid).status_code == 422
    assert api_client.post(f"{endpoint}/test", json=invalid).status_code == 422
    body = invalid | {"base_url": "https://trusted.test/v1"}
    assert api_client.put(endpoint, json=body).status_code == 200
    row = llm_keys.find_key(as_user, "custom")
    assert row is not None
    key, model, base_url = llm_keys.read_key(as_user, row)
    assert (key.get_secret_value(), model, base_url) == (KEY, body["model"], body["base_url"])
    monkeypatch.setattr(settings, "HARVIE_CUSTOM_LLM_BASE_URLS", "")
    assert api_client.post(f"{endpoint}/test").json()["status"] == "error"


def test_custom_probe_uses_the_openai_compatible_wire_format(api_client, monkeypatch):
    base_url = "https://trusted.test/v1"
    monkeypatch.setattr(settings, "HARVIE_CUSTOM_LLM_BASE_URLS", base_url)

    def handle(request):
        assert str(request.url) == f"{base_url}/chat/completions"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        payload = json.loads(request.content)
        assert payload["model"] == "org/model"
        assert payload["max_tokens"] == 32
        assert payload["messages"] == [{"role": "user", "content": "Reply with OK."}]
        return Response(200, json={
            "id": "test-probe", "model": "org/model", "object": "chat.completion", "created": 123,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
        })

    def client(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return Client(transport=MockTransport(handle), **kwargs)

    monkeypatch.setattr(llm_providers, "Client", client)
    response = api_client.post("/settings/api-keys/custom/test", json={
        "key": KEY, "base_url": base_url, "model": "org/model",
    })
    assert response.json() == {"provider": "custom", "status": "valid"}


def test_cached_tool_and_structured_wrappers_resolve_concurrent_users(as_user, monkeypatch):
    other = f"{as_user}-other"
    llm_keys.save_key(as_user, "groq", SecretStr(KEY))
    llm_keys.save_key(other, "openai", SecretStr(OTHER_KEY))
    assert llm_keys.select_provider(other, "openai")
    barrier = Barrier(2)

    class Client:
        model = "test"

        def __init__(self, value):
            self.value = value

        def bind_tools(self, tools):
            assert tools == ["sample"]
            return self

        def with_structured_output(self, schema, **kwargs):
            return self

        def invoke(self, message, config):
            if self.value != "app":
                assert not config["callbacks"]
                barrier.wait(timeout=5)
            return self.value

    monkeypatch.setattr(llm, "build_personal_model", lambda provider, key, **kwargs: Client(key))
    lazy = llm._LazyLLM({"groq": lambda: Client("app")})

    def invoke(wrapper, user):
        token = set_request_user_id(user)
        try:
            return wrapper.invoke("hello")
        finally:
            reset_request_user_id(token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for wrapper in (lazy, lazy.bind_tools(["sample"]), lazy.with_structured_output(dict)):
            first = pool.submit(invoke, wrapper, as_user)
            second = pool.submit(invoke, wrapper, other)
            assert (first.result(timeout=6), second.result(timeout=6)) == (KEY, OTHER_KEY)
    llm_keys.delete_key(as_user, "groq")
    assert lazy.invoke("hello") == "app"


def test_runtime_maps_error_without_falling_back_or_exposing_provider_response(as_user, monkeypatch, caplog):
    llm_keys.save_key(as_user, "groq", SecretStr(KEY))

    class Client:
        def invoke(self, message, config):
            logging.getLogger("groq._base_client").debug("Mock SDK log %s", KEY)
            error = RuntimeError(KEY)
            error.status_code = 401
            raise error

    def must_not_use_default():
        pytest.fail("A bad personal key must not use app defaults")

    monkeypatch.setattr(llm, "build_personal_model", lambda *args, **kwargs: Client())
    lazy = llm._LazyLLM({"groq": must_not_use_default, "gemini": must_not_use_default})
    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderKeyError) as error:
        lazy.invoke("hello")
    assert error.value.status == "invalid_key"
    assert error.value.__context__ is None and KEY not in str(error.value) and KEY not in caplog.text
    assert llm_keys.list_keys(as_user)[0]["status"] == "invalid_key"


@pytest.mark.parametrize("provider", ["gemini", "openrouter"])
def test_saved_key_for_configured_fallback_is_used(as_user, monkeypatch, provider):
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_PROVIDER", provider)
    llm_keys.save_key(as_user, provider, SecretStr(KEY))
    calls = []

    def broken():
        raise OSError("no app default")

    def build(provider, key, **kwargs):
        calls.append((provider, key))
        return SimpleNamespace(invoke=lambda *args: "reply")

    monkeypatch.setattr(llm, "build_personal_model", build)
    assert llm._LazyLLM({"groq": broken, provider: broken}).invoke("hello") == "reply"
    assert calls == [(provider, KEY)]


def test_personal_rate_limit_retries_only_the_saved_key(as_user, monkeypatch):
    llm_keys.save_key(as_user, "groq", SecretStr(KEY))
    attempts = []

    def limit(message, config):
        attempts.append((message, config))
        error = RuntimeError(KEY)
        error.status_code = 429
        raise error

    def build(provider, key, **kwargs):
        assert (provider, key) == ("groq", KEY)
        return SimpleNamespace(invoke=limit)

    def must_not_use_default():
        pytest.fail("A rate-limited personal key must never switch credentials")

    monkeypatch.setattr(llm, "build_personal_model", build)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    lazy = llm._LazyLLM({"groq": must_not_use_default, "gemini": must_not_use_default})
    with pytest.raises(ProviderKeyError) as error:
        lazy.invoke("hello")
    assert error.value.status == "quota_exceeded"
    assert KEY not in str(error.value)
    assert attempts == [("hello", {"callbacks": []})] * 3
    assert llm_keys.list_keys(as_user)[0]["status"] == "quota_exceeded"


def test_existing_groq_key_keeps_precedence_on_the_cloudflare_route(as_user, monkeypatch):
    llm_keys.save_key(as_user, "groq", SecretStr(KEY))

    def fail():
        pytest.fail("Existing automatic BYOK should avoid app credentials")

    def build(provider, key, **kwargs):
        assert (provider, key) == ("groq", KEY)
        return SimpleNamespace(invoke=lambda *args: "reply")

    monkeypatch.setattr(llm, "build_personal_model", build)
    assert llm._LazyLLM({"cloudflare": fail, "groq": fail, "requesty": fail}).invoke("hello") == "reply"


def test_alternative_app_settings_never_serialize_the_server_key(api_client, monkeypatch):
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_PROVIDER", "openrouter")
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_API_KEY", KEY)
    options = api_client.get("/settings/llm")
    keys = api_client.get("/settings/api-keys")
    assert options.json()["fallback_provider"] == "openrouter"
    assert {row["provider"]: row["status"] for row in keys.json()}["openrouter"] == "app_default"
    assert KEY not in options.text + keys.text
