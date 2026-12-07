from types import SimpleNamespace

from harvie.core.config import settings
from harvie.integrations.composio.session import session_manager
from harvie.memory.feed import create_feed_item


def test_read_and_dismiss_only_affect_the_signed_in_users_notices(api_client, as_user):
    item = create_feed_item(as_user, "briefing", "Test notice")
    other = {"x-harvie-user-id": f"{as_user}-other"}
    endpoint = f"/feed/{item['id']}"
    assert api_client.delete(endpoint, headers=other).status_code == 204
    assert api_client.post(f"{endpoint}/read", headers=other).status_code == 404
    assert api_client.get("/feed").json()["unread_count"] == 1
    for _ in range(2):
        assert api_client.post(f"{endpoint}/read").json()["read"] is True
    assert api_client.get("/feed").json()["unread_count"] == 0
    assert len(api_client.get("/feed?include_read=true").json()["items"]) == 1
    assert api_client.delete(endpoint).status_code == 204
    assert api_client.delete(endpoint).status_code == 204
    assert not api_client.get("/feed?include_read=true").json()["items"]

    unread = create_feed_item(as_user, "update", "Unread notice")
    assert api_client.delete(f"/feed/{unread['id']}").status_code == 204
    assert api_client.get("/feed").json()["unread_count"] == 0


def test_integration_status_only_reports_real_expiry_and_prefers_active(api_client, as_user, monkeypatch):
    monkeypatch.setattr(settings, "COMPOSIO_API_KEY", "fake-composio-key")
    monkeypatch.setattr(session_manager, "connected_toolkits", lambda: ["gmail"])

    def account(slug, status):
        return SimpleNamespace(toolkit=SimpleNamespace(slug=slug), status=status)

    def list_accounts(*, user_ids, statuses, cursor):
        assert user_ids == [as_user] and statuses == ["EXPIRED"]
        if not cursor:
            return SimpleNamespace(items=[account("gmail", "EXPIRED"), account("slack", "INITIATED")], next_cursor="next")
        return SimpleNamespace(items=[account("googlecalendar", "EXPIRED")], next_cursor=None)

    provider = SimpleNamespace(client=SimpleNamespace(connected_accounts=SimpleNamespace(list=list_accounts)))
    monkeypatch.setattr(session_manager, "initialize", lambda: provider)
    assert api_client.get("/integrations/connected").json() == {"toolkits": ["gmail"], "expired": ["googlecalendar"]}
