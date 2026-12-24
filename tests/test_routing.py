import pytest
from harvie.core.jev import gate_turn
from harvie.memory.persona import update_persona
from harvie.tasks import store, runner


@pytest.mark.parametrize("available", [True, False])
def test_routes_even_if_classifier_is_wrong_or_down(monkeypatch, available):
    monkeypatch.setattr("harvie.core.jev.jev_evaluate", lambda *args: {"turn_kind": {"choice": "chat"}} if available else None)
    assert gate_turn("Summarize this email in the background").turn_kind == "work"
    assert gate_turn("Research competitors and prepare a report").turn_kind == "work"
    assert gate_turn("What's running in the background?").progress
    assert gate_turn("What needs my attention?").progress
    assert not gate_turn("Check my calendar").progress
    assert gate_turn("Summarize this email").turn_kind == "chat"


def test_chat_status_work_and_replay(api_client, as_user, monkeypatch):
    update_persona({}, onboarding_complete=True)
    monkeypatch.setattr("harvie.core.jev.jev_evaluate", lambda *args: None)
    monkeypatch.setattr(runner.TaskWorker, "running", True)
    reply = api_client.post("/chat", json={"message": "What needs my attention?"}).json()
    assert "Nothing in flight" in reply["answer"]
    data = dict(session_id=reply["session_id"], message="Compare those two proposals in the background", request_id="abc")
    first = api_client.post("/chat", json=data).json()
    assert first["task_id"] and "queued" in first["answer"]
    assert api_client.post("/chat", json=data).json()["task_id"] == first["task_id"]
    assert len(store.list_tasks(as_user)) == 1
    store.cancel_task(first["task_id"], as_user)
    monkeypatch.setattr(runner.TaskWorker, "running", False)
    data["request_id"] = "other"
    assert "unavailable" in api_client.post("/chat", json=data).json()["answer"]


def test_retired_node_and_resume(as_user):
    from harvie.core.graph import compiled_graph
    from harvie.memory.tier2_session import checkpointer, get_thread_config
    from harvie.memory.conversation import write_state
    config = get_thread_config("resume")
    assert "run_daily_checkup" not in compiled_graph.nodes
    compiled_graph.update_state(config, {"user_input": "Hello"}, as_node="load_context")
    saved = checkpointer.get_tuple(config)
    assert saved
    cp = saved.checkpoint
    for key in ("channel_versions", "channel_values"):
        cp[key]["branch:to:run_daily_checkup"] = cp[key].pop("branch:to:generate_answer")
    config["configurable"]["checkpoint_ns"] = ""
    checkpointer.put(config, cp, saved.metadata, cp["channel_versions"])
    assert compiled_graph.get_state(config).next == ("generate_answer",)
    write_state("resume", {"current_task": "preserved"}, preserve_pending=True)
    assert compiled_graph.get_state(config).next == ("generate_answer",)
