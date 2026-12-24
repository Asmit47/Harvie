from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from harvie.integrations.composio.session import session_manager, TemporaryServiceError
from harvie.memory.pending_actions import create_pending_action, get_pending_action
from harvie.tasks import store


def proposal(user):
    return create_pending_action(user, kind="Send", app="gmail", tool="GMAIL_SEND_EMAIL",
                                 arguments={"subject": "draft"}, source="chat", operation_scope="one", account="test-account")


def test_two_reviewers_and_changed_arguments(api_client, as_user, monkeypatch):
    item = proposal(as_user)
    assert item["id"] == proposal(as_user)["id"]
    path = "/pending-actions/" + item["id"]
    version = item["updated_at"]
    calls = []

    def execute(action):
        calls.append(action["arguments"])
        return '{"id": "receipt"}'

    monkeypatch.setattr("harvie.api.routes.feed.execute_approved", execute)
    edited = api_client.patch(path, json={"arguments": {"subject": "final"}, "version": version}).json()
    assert api_client.post(path + "/approve", json={"version": version}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: api_client.post(path + "/approve", json={"version": edited["version"]}), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert calls == [{"subject": "final"}]
    assert get_pending_action(as_user, item["id"])["execution_status"] == "verified"


def test_lost_reply(api_client, as_user, monkeypatch):
    item = proposal(as_user)
    calls = []

    def lose(*args, **kwargs):
        calls.append(args)
        raise TemporaryServiceError("lost reply")

    monkeypatch.setattr(session_manager, "review_account", lambda *a: "test-account")
    monkeypatch.setattr(session_manager, "get_session", lambda *a: SimpleNamespace(execute=lose))
    path = "/pending-actions/" + item["id"] + "/approve"
    body = {"version": item["updated_at"]}
    assert api_client.post(path, json=body).json()["execution_status"] == "unknown"
    assert api_client.post(path, json=body).status_code == 409
    assert len(calls) == 1


def test_reject_blocks_send(api_client, as_user):
    item = proposal(as_user)
    path = "/pending-actions/" + item["id"]
    body = {"version": item["updated_at"]}
    assert api_client.post(path + "/reject", json=body).json()["status"] == "rejected"
    assert api_client.post(path + "/approve", json=body).status_code == 409


def test_queue_replay_and_cancel(as_user, monkeypatch):
    from harvie.tasks import runner
    from harvie.memory.feed import list_feed
    from harvie.memory.pending_actions import list_pending_actions

    def queue(text):
        return store.create_task(as_user, "draft", text, origin_session_id="session", request_id="one")
    task = queue("job")
    assert queue("job")["id"] == task["id"]
    with pytest.raises(ValueError):
        queue("changed")
    claimed = store.claim_next_task()
    assert claimed["id"] == task["id"]

    def cancel(*a, **kw):
        store.cancel_task(task["id"], as_user)
        return {"answer": "completed"}

    monkeypatch.setattr(runner.compiled_graph, "invoke", cancel)
    assert runner.task_worker.execute(claimed)["status"] == "cancelled"
    assert not list_feed(as_user) and not list_pending_actions(as_user)


def test_revoked_reviewed_account_blocks_dispatch(api_client, as_user, monkeypatch):
    from harvie.integrations.composio.session import AuthenticationError

    item = proposal(as_user)

    def revoked(toolkit, account):
        assert toolkit == "gmail" and account == "test-account"
        raise AuthenticationError("revoked")

    monkeypatch.setattr(session_manager, "review_account", revoked)
    monkeypatch.setattr(session_manager, "get_session", lambda *args: pytest.fail("unexpected dispatch"))
    path = "/pending-actions/" + item["id"]
    data = api_client.post(path + "/approve", json={"version": item["updated_at"]}).json()
    assert data["execution_status"] == "failed"
    assert api_client.get(path).json()["execution_status"] == "failed"
