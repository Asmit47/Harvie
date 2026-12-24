"""Matched synthetic trials through the real Chat, checkpoint and worker paths.

Use a disposable local database. No connected app is called. Opt in separately
to synthetic Groq requests and to publishing the measurements in harvie-tests.
"""
import argparse
import hashlib
import json
import os
import statistics
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import tiktoken
from dotenv import dotenv_values
from langchain_core.messages import AIMessage, convert_to_openai_messages
from langchain_core.utils.function_calling import convert_to_openai_tool

CASES = {
    "greeting": "Hello",
    "status": "What needs my attention?",
    "calendar": "What is on my schedule today?",
    "memory": "Remember our previous project decision?",
    "document": "Read Google document abc123 and summarize it.",
    "background": "Summarize this in the background: our code word is ORCHID.",
    "work": "Research and compare these proposals and prepare a report: A costs 8, B costs 4.",
    "lost_reply": "Simulated approved send with a lost reply",
}
# Uncached list price per million tokens. https://console.groq.com/docs/model/openai/gpt-oss-20b
# https://console.groq.com/docs/model/openai/gpt-oss-120b
PRICES = {"openai/gpt-oss-20b": (.17, .36), "openai/gpt-oss-120b": (.33, .71)}


def trial(case, live, keys, enc, model):
    from harvie.api.routes import chat
    from harvie.core import jev
    from harvie.core.identity import set_request_user_id, reset_request_user_id
    from harvie.integrations.composio import session
    from harvie.memory.persona import update_persona
    from harvie.memory.tier3_knowledge import knowledge_base
    from types import SimpleNamespace
    from harvie.tasks import runner, store

    uid = "bench-" + uuid.uuid4().hex
    request = uuid.uuid4().hex
    token = set_request_user_id(uid)
    stats = dict(case=case, request=request, inputs=[], outputs=[], models=[], tool_calls=0,
                 gate_calls=0, effects=0, live=live, success=False, cost_usd=None)
    update_persona({"name": "Sam"}, onboarding_complete=True)
    memory = SimpleNamespace(search=SimpleNamespace(memories=lambda **kw: SimpleNamespace(results=[
        SimpleNamespace(memory="Choose ORCHID", similarity=.95, id="1"),
        SimpleNamespace(memory="Choose ORCHID", similarity=.92, id="1"),
        SimpleNamespace(memory="Unrelated", similarity=.2, id="2"),
    ])))
    schemas = []
    tools = []
    result_text = "ORCHID"
    real = None
    if live:
        from langchain_groq import ChatGroq
        real = ChatGroq(api_key=keys["GROQ_API_KEY"], model=model,
                        temperature=0, max_retries=0, max_tokens=256, timeout=12)

    def gate(*args, **kwargs):
        # Simulate a Jev outage except for the standard Work control.
        stats["gate_calls"] += 1
        if case == "work":
            return {"turn_kind": {"choice": "work"}, "model_tier": {"choice": "deep"},
                    "has_preference_signal": {"noul": 0}}
        return None

    class Model:
        def __init__(self, tier):
            self.tier = tier

        def bind_tools(self, selected):
            nonlocal schemas, tools
            schemas = [convert_to_openai_tool(t) for t in selected]
            tools = [t.name for t in selected]
            return self

        def invoke(self, messages, **kwargs):
            stats["models"].append(self.tier)
            if live:
                answer = (real.bind_tools(schemas) if schemas else real).invoke(messages)
                usage = answer.usage_metadata
                actual_model = answer.response_metadata.get("model_name", real.model_name)
                stats["models"][-1] = actual_model
                if usage:
                    stats["inputs"].append(usage["input_tokens"])
                    stats["outputs"].append(usage["output_tokens"])
                    if actual_model in PRICES:
                        i, o = PRICES[actual_model]
                        stats["cost_usd"] = (stats["cost_usd"] or 0) + (usage["input_tokens"] * i + usage["output_tokens"] * o) / 1e6
                # Live probes never submit a provider-generated tool call.
                return AIMessage(content=answer.content if not answer.tool_calls else "")
            payload = json.dumps([convert_to_openai_messages(messages), schemas], ensure_ascii=False)
            if case == "memory":
                stats["memory_ok"] = payload.count("Choose ORCHID") == 1 and "Unrelated" not in payload
            stats["inputs"].append(len(enc.encode_ordinary(payload)))
            answer = AIMessage(content=result_text)
            if case in ("document", "calendar") and len(stats["inputs"]) == 1:
                name, args = ("google_docs_read_document", {"document_id": "abc123"}) if case == "document" else ("google_calendar_list_todays_events", {})
                if name in tools:
                    answer = AIMessage(content="", tool_calls=[dict(name=name, args=args, id="lookup")])
            stats["outputs"].append(len(enc.encode_ordinary(json.dumps(convert_to_openai_messages([answer])))))
            return answer

    def simulated(*args, **kwargs):
        stats["tool_calls"] += 1
        return result_text + (" budget" * 6000 if case == "document" else "")

    def lost():
        stats["effects"] += 1
        raise session.TemporaryServiceError("simulated lost response")

    from harvie.nodes import generate_answer as node
    node._BOUND_CACHE.clear()
    start = time.perf_counter()
    try:
        if case == "lost_reply":
            with patch.object(session, "RETRY_DELAYS_SECONDS", (0, 0, 0)):
                try:
                    session.ComposioSessionManager(api_key="offline")._with_retries("TEST_ONLY_WRITE", lost)
                except session.IntegrationError:
                    pass
            stats["success"] = stats["effects"] == 1
            return stats
        with (patch.object(knowledge_base, "client", memory), patch.object(node, "llm", Model("deep")), patch.object(node, "quick_llm", Model("quick")),
              patch.object(jev, "jev_evaluate", gate), patch.object(chat, "spawn_learning"),
              patch.object(runner.TaskWorker, "running", True),
              patch.object(session.session_manager, "execute", simulated)):
            reply = chat.chat(chat.ChatRequest(message=CASES[case], request_id=request))
            stats["reply_ms"] = round((time.perf_counter() - start) * 1000, 2)
            stats["lane"] = "work" if reply.task_id else "chat"
            text = reply.answer
            if reply.task_id:
                task = store.claim_next_task()
                assert task and task["id"] == reply.task_id
                stats["task_id"] = task["id"]
                stats["queue_ms"] = round((time.perf_counter()-start)*1000 - stats["reply_ms"], 2)
                done = runner.task_worker.execute(task)
                text = done["result_summary"] if done["status"] == "completed" else ""
            ok = bool(text.strip()) and bool(reply.task_id) == (case in {"work", "background"})
            if case == "memory":
                ok &= stats.get("memory_ok", False)
            if case == "status":
                ok &= not stats["models"] and not stats["tool_calls"]
            if case in {"calendar", "document"}:
                ok &= stats["tool_calls"] == 1
            if case == "background":
                ok &= "ORCHID" in text.upper()
            stats.update(success=ok, schemas=len(schemas))
    except Exception as exc:
        stats["error"] = type(exc).__name__
        if os.getenv("HARVIE_BENCH_DEBUG"):
            raise
    finally:
        stats["elapsed_ms"] = round((time.perf_counter()-start)*1000, 2)
        reset_request_user_id(token)
    return stats


def main():
    args = argparse.ArgumentParser()
    args.add_argument("label")
    args.add_argument("--repeat", type=int, default=3)
    args.add_argument("--live", action="store_true")
    args.add_argument("--publish", action="store_true")
    args.add_argument("--model", choices=PRICES, default="openai/gpt-oss-20b")
    args.add_argument("--pace-seconds", type=float, default=35)
    args.add_argument("--output", type=Path, required=True)
    opts = args.parse_args()
    if opts.repeat < 1 or opts.pace_seconds < 0 or not os.environ.get("DATABASE_URL", "").startswith("postgresql:///postgres?host=/"):
        args.error("Use a fresh disposable local PostgreSQL socket database")
    keys = {k:v for k,v in dotenv_values(".env").items() if k in ("LANGSMITH_API_KEY","GROQ_API_KEY")}
    os.environ.update(PYTHON_DOTENV_DISABLED="1", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    for k in ("SUPERMEMORY_API_KEY", "COMPOSIO_API_KEY", "TAVILY_API_KEY", "TYPESAFE_API_KEY"):
        os.environ.pop(k, None)
    from harvie.core.db import init_db, close_pool
    # Forbid real app sessions, including discovery and OAuth. Only Groq
    # (opt-in synthetic model input) and LangSmith (metrics) use the network.
    from harvie.integrations.composio.session import ComposioSessionManager
    patch.object(ComposioSessionManager, "initialize", side_effect=AssertionError("external integration disabled")).start()
    init_db()
    enc = tiktoken.get_encoding("o200k_base")
    manifest = [(case, False) for case in CASES]
    if opts.live:
        manifest += [("greeting", True), ("background", True)]
    rows = []
    start = datetime.now(timezone.utc)
    next_live = 0.0
    try:
        for n in range(opts.repeat):
            for case, live in manifest:
                if live:
                    time.sleep(max(0, next_live - time.monotonic()))
                    next_live = time.monotonic() + opts.pace_seconds
                r = trial(case, live, keys, enc, opts.model)
                rows.append(dict(r, iteration=n))
    finally:
        close_pool()
    assert [(r["case"], r["live"]) for r in rows] == manifest * opts.repeat
    digest = hashlib.sha256()
    for file in sorted(Path(__file__).resolve().parents[1].joinpath("harvie").rglob("*.py")):
        digest.update(file.read_bytes())
    report = dict(label=opts.label, revision=digest.hexdigest(), rows=rows)
    opts.output.write_text(json.dumps(report, indent=2))
    for case, live in manifest:
        runs = [r for r in rows if (r["case"], r["live"]) == (case, live)]
        print(case, "live" if live else "mock", sum(r["success"] for r in runs), "/",
              len(runs), "tokens", [sum(r["inputs"]) for r in runs], "ms",
              statistics.median(r["elapsed_ms"] for r in runs), [r.get("error") for r in runs])
    if opts.publish:
        from langsmith import Client
        client = Client(api_key=keys["LANGSMITH_API_KEY"], auto_batch_tracing=False, timeout_ms=10000)
        run_id = uuid.uuid4()
        client.create_run("harvie:harness:" + opts.label, inputs={"cases": list(CASES)}, run_type="chain",
                          project_name="harvie-tests", id=run_id, start_time=start, end_time=datetime.now(timezone.utc),
                          outputs=report, tags=["harness", opts.label])
        for delay in (1, 2, 4):
            time.sleep(delay)
            try:
                saved = client.read_run(run_id)
                if saved.outputs["revision"] == report["revision"]:
                    url = client.get_run_url(run=saved)
                    report.update(run_id=str(run_id), run_url=url)
                    opts.output.write_text(json.dumps(report, indent=2))
                    print("Verified", url)
                    return
            except Exception:
                continue
        raise RuntimeError(f"Unconfirmed LangSmith run {run_id}")


if __name__ == "__main__":
    main()
