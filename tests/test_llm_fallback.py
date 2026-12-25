"""Model retries, failover, and chat recovery through the existing graph."""

import json
import logging
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import Mock

import httpx
import pytest
from groq import APIStatusError, APITimeoutError, RateLimitError
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langsmith import get_tracing_context

from harvie.core import llm, llm_providers
from harvie.core.config import settings
from harvie.core.llm import _LazyLLM, check_groq_api_key
from harvie.core.llm_providers import AppModelError


SERVER_KEY = "fake-server-key-that-must-stay-private"
LIMIT_REPLY = (
    "Harvie’s free AI usage limit has been reached. "
    "Try again later or connect your own API key to continue."
)


def provider_error(status, *, headers=None, code=None):
    body = {"error": {"code": code, "message": SERVER_KEY}}
    response = httpx.Response(status, headers=headers, json=body, request=httpx.Request("POST", "https://provider.test"))
    error_type = RateLimitError if status == 429 else APIStatusError
    return error_type(SERVER_KEY, response=response, body=body)


def test_structured_output_does_not_call_fallback_on_success():
    def fallback_builder():
        raise AssertionError("fallback builder should not run")

    class Primary:
        model = "primary-model"

        def with_structured_output(self, schema, **kwargs):
            class Runner:
                def invoke(self, *args, **invoke_kwargs):
                    return {"ok": True}
            return Runner()

    llm = _LazyLLM(lambda: Primary(), fallback_builder)
    assert llm.with_structured_output(dict).invoke("hello") == {"ok": True}


def test_structured_output_falls_back_on_auth_error():
    calls = {"fallback": 0}

    class Primary:
        model = "groq-model"

        def with_structured_output(self, schema, **kwargs):
            class Runner:
                def invoke(self, *args, **invoke_kwargs):
                    raise provider_error(401)
            return Runner()

    class Fallback:
        model = "gemini-model"

        def with_structured_output(self, schema, **kwargs):
            calls["fallback"] += 1

            class Runner:
                def invoke(self, *args, **invoke_kwargs):
                    return {"ok": True}
            return Runner()

    llm = _LazyLLM(lambda: Primary(), lambda: Fallback())
    assert llm.with_structured_output(dict).invoke("hello") == {"ok": True}
    assert calls["fallback"] == 1


def test_retry_after_recovers_on_primary(monkeypatch):
    sleeps = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleeps)
    primary = Mock()
    primary.invoke.side_effect = [provider_error(429, headers={"Retry-After": "2"}), "reply"]
    fallback = Mock()

    assert _LazyLLM(lambda: primary, fallback, provider="groq").invoke("hello") == "reply"
    assert primary.invoke.call_count == 2
    assert primary.invoke.call_args_list[0] == primary.invoke.call_args_list[1]
    sleeps.assert_called_once_with(2.0)
    fallback.assert_not_called()


def test_retry_budget_applies_to_each_provider(monkeypatch):
    sleeps = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleeps)
    primary, fallback = Mock(), Mock()
    primary.invoke.side_effect = provider_error(429, headers={"Retry-After": "2"})
    fallback.invoke.side_effect = provider_error(429)

    with pytest.raises(AppModelError, match=LIMIT_REPLY) as error:
        _LazyLLM(lambda: primary, lambda: fallback, provider="groq").invoke("hello")

    assert error.value.status == "free_usage_limit"
    assert error.value.__context__ is None
    assert primary.invoke.call_count == 2
    assert fallback.invoke.call_count == 3
    assert [call.args[0] for call in sleeps.call_args_list] == [2.0, 0.5, 1.0]


@pytest.mark.parametrize(("status", "expected"), [
    (401, "invalid_key"), (503, "unavailable"), (504, "timeout"),
])
def test_mixed_failures_keep_a_specific_safe_error(status, expected, monkeypatch, caplog):
    sleeps = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleeps)
    primary, fallback = Mock(), Mock()
    expires = format_datetime(datetime.now(timezone.utc) + timedelta(hours=1), usegmt=True)
    primary.invoke.side_effect = provider_error(429, headers={"Retry-After": expires})

    def fail(*args):
        assert args[1]["callbacks"] == []
        assert get_tracing_context()["enabled"] is False
        logging.getLogger("openai._base_client").debug("Echoed key: %s", SERVER_KEY)
        raise provider_error(status)

    fallback.invoke.side_effect = fail
    with caplog.at_level(logging.DEBUG), pytest.raises(AppModelError) as error:
        _LazyLLM(lambda: primary, lambda: fallback, provider="groq").invoke("hello", {"callbacks": [Mock()]})
    assert error.value.status == expected
    assert SERVER_KEY not in str(error.value) + caplog.text
    assert error.value.__context__ is None
    assert primary.invoke.call_count == 1
    assert fallback.invoke.call_count == 1
    sleeps.assert_not_called()


def test_hard_quota_fails_over_immediately_and_preserves_provider_outage(monkeypatch):
    sleeps = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleeps)
    primary, fallback = Mock(), Mock()
    primary.invoke.side_effect = provider_error(503)
    fallback.invoke.side_effect = provider_error(429, code="insufficient_quota")
    with pytest.raises(AppModelError) as error:
        _LazyLLM(lambda: primary, lambda: fallback, provider="groq").invoke("hello")
    assert error.value.status == "unavailable"
    assert primary.invoke.call_count == fallback.invoke.call_count == 1
    sleeps.assert_not_called()


def test_unconfigured_alternative_does_not_use_key_from_another_provider(monkeypatch):
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_PROVIDER", "openrouter")
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_API_KEY", "")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", SERVER_KEY)
    client_builder = Mock()
    monkeypatch.setattr(llm_providers, "_build_model", client_builder)
    primary = Mock()
    primary.invoke.side_effect = provider_error(429, headers={"Retry-After": "60"})

    with pytest.raises(AppModelError) as error:
        _LazyLLM(lambda: primary, llm._build_fallback_llm, provider="groq").invoke("hello")
    assert error.value.status == "configuration"
    client_builder.assert_not_called()


def test_invalid_request_does_not_fail_over():
    primary = Mock()
    primary.invoke.side_effect = provider_error(400)
    fallback = Mock()
    with pytest.raises(AppModelError) as error:
        _LazyLLM(lambda: primary, fallback, provider="groq").invoke("hello")
    assert error.value.status == "error"
    fallback.assert_not_called()


def test_alternative_uses_only_its_own_server_key(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_PROVIDER", "openrouter")
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_API_KEY", SERVER_KEY)
    monkeypatch.setattr(settings, "HARVIE_FALLBACK_MODEL", "org/model")
    requests = []

    def handle(request):
        requests.append((str(request.url), request.headers["authorization"], json.loads(request.content)["model"]))
        if request.url.host == "api.groq.com":
            return httpx.Response(429, headers={"Retry-After": "60"}, json={"error": {"message": "rate limit"}})
        return httpx.Response(200, json={
            "id": "test", "model": "org/model", "object": "chat.completion", "created": 123,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
        })

    monkeypatch.setattr(llm_providers, "Client", lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handle), **kwargs))
    lazy = _LazyLLM(lambda: llm.build_app_model("groq", quick=True), llm._build_fallback_llm, provider="groq", quick=True)
    assert lazy.invoke("hello").content == "OK"
    assert requests == [
        ("https://api.groq.com/openai/v1/chat/completions", "Bearer test-groq-key", settings.GROQ_QUICK_LLM_MODEL),
        ("https://openrouter.ai/api/v1/chat/completions", f"Bearer {SERVER_KEY}", "org/model"),
    ]


def test_gemini_wrapper_preserves_retry_after(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", SERVER_KEY)
    sleeps = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleeps)
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {
            "code": 429, "status": "RESOURCE_EXHAUSTED", "message": SERVER_KEY,
        }})

    gemini = llm_providers.ChatGoogleGenerativeAI

    def build_gemini(**kwargs):
        kwargs["client_args"]["transport"] = httpx.MockTransport(handle)
        return gemini(**kwargs)

    monkeypatch.setattr(llm_providers, "ChatGoogleGenerativeAI", build_gemini)
    with pytest.raises(AppModelError) as error:
        _LazyLLM(llm._build_fallback_llm, provider="gemini").invoke("hello")
    assert error.value.status == "quota_exceeded"
    assert len(requests) == 3
    assert [call.args[0] for call in sleeps.call_args_list] == [1.0, 1.0]


@pytest.mark.parametrize("limited", [True, False], ids=["dual-quota", "timeout-then-resume"])
def test_chat_with_completed_tool_handles_model_error_without_repeating_action(api_client, monkeypatch, limited):
    from harvie.core.graph import compiled_graph
    from harvie.core.jev import JevTurnDecision
    from harvie.memory.persona import update_persona
    from harvie.memory.tier2_session import get_thread_config
    from harvie.tools import APP_GROUPS

    update_persona({}, onboarding_complete=True)
    session_id = api_client.post("/sessions").json()["id"]
    decision = JevTurnDecision(relevant_apps={"gmail"}, needs_persona=False)
    monkeypatch.setattr("harvie.api.routes.chat.gate_turn", lambda *args, **kwargs: decision)
    monkeypatch.setattr("harvie.api.routes.chat.spawn_learning", Mock())
    monkeypatch.setattr(llm.time, "sleep", Mock())
    action = Mock(return_value='{"status":"pending","action_id":"test-action","effect":"none"}')

    def propose_email(subject: str) -> str:
        return action(subject)

    tool = StructuredTool.from_function(propose_email, name="gmail_send_email", description="Propose an email")
    monkeypatch.setitem(APP_GROUPS, "gmail", [tool])
    first = AIMessage("", tool_calls=[{"name": tool.name, "args": {"subject": "Test"}, "id": "test-call"}])
    primary, fallback = Mock(), Mock()
    primary.bind_tools.return_value = primary
    fallback.bind_tools.return_value = fallback
    if limited:
        rate_limit = provider_error(429)
        primary.invoke.side_effect = [first, rate_limit, rate_limit, rate_limit]
        fallback.invoke.side_effect = provider_error(429)
    else:
        timeout = APITimeoutError(httpx.Request("POST", "https://provider.test"))
        primary.invoke.side_effect = [first, timeout, AIMessage("An email proposal is ready.")]
        fallback.invoke.side_effect = timeout

    lazy = _LazyLLM(lambda: primary, lambda: fallback, provider="groq")
    monkeypatch.setattr("harvie.nodes.generate_answer._model", lambda tier, tools: lazy.bind_tools(tools))
    request = {"session_id": session_id, "request_id": "send-test", "message": "Send a test email"}
    response = api_client.post("/chat", json=request)
    if limited:
        assert response.status_code == 200
        assert response.json()["answer"] == LIMIT_REPLY
        assert response.json()["has_tool_calls"] is True
        assert response.json()["cards"][0]["id"] == "approval-test-action"
        assert not compiled_graph.get_state(get_thread_config(session_id)).next
        saved = api_client.get(f"/sessions/{session_id}").json()["conversation_history"]
        assert saved[-1]["settings_view"] == "api-keys"
        assert saved[-1]["reply_to"] == "user:send-test"
        assert api_client.post("/chat", json=request).json()["answer"] == LIMIT_REPLY
        assert primary.invoke.call_count == 4
        assert fallback.invoke.call_count == 3
    else:
        assert response.status_code == 504
        assert "took too long" in response.json()["detail"]
        assert compiled_graph.get_state(get_thread_config(session_id)).next == ("generate_answer",)
        assert api_client.post("/chat", json=request).json()["answer"] == "An email proposal is ready."

    action.assert_called_once_with("Test")
    for call in primary.invoke.call_args_list[1:] + fallback.invoke.call_args_list:
        tool_results = [message for message in call.args[0] if isinstance(message, ToolMessage)]
        assert [message.tool_call_id for message in tool_results] == ["test-call"]
    assert SERVER_KEY not in response.text


def test_cli_displays_dual_quota_as_a_saved_reply(as_user, monkeypatch):
    from harvie.core.graph import compiled_graph
    from harvie.entrypoints.cli import ask_harvie
    from harvie.memory.tier2_session import get_thread_config

    primary, fallback = Mock(), Mock()
    primary.invoke.side_effect = provider_error(429, code="insufficient_quota")
    fallback.invoke.side_effect = provider_error(429, headers={"Retry-After": "60"})
    monkeypatch.setattr("harvie.nodes.generate_answer._model", lambda tier, tools: _LazyLLM(lambda: primary, lambda: fallback))

    assert ask_harvie("Hello", "quota-test") == LIMIT_REPLY
    state = compiled_graph.get_state(get_thread_config("quota-test"))
    assert state.values["conversation_history"][-1]["content"] == LIMIT_REPLY
    assert not state.next


def test_groq_startup_check_is_skipped_during_pytest(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("startup check should not reach Groq from tests")

    monkeypatch.setattr(llm, "Client", fail)
    check_groq_api_key()
