"""Compare candidate model adapters on synthetic conversations and local tool fixtures.

Run `python -m benchmarks.model_routing` for offline wire checks. Add `--live`
to measure actual provider responses using backend credentials and synthetic data.
"""

import argparse
import json
import re
import time
from dataclasses import dataclass
from unittest.mock import patch

import httpx
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool


RECORDS = {
    "atlas": "Atlas charges $80 plus a $15 setup fee.",
    "beacon": "Beacon charges $90 with no setup fee.",
    "room-10": "The room is booked at 10:00.",
    "room-11": "The room is free at 11:00.",
}


@tool
def lookup_record(record_id: str) -> str:
    """Read a synthetic offer or room reservation by its exact ID."""
    return RECORDS.get(record_id, "Unknown record.")


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    required_text: tuple[str, ...]
    records: tuple[str, ...]
    fixture_answer: str
    forbidden_text: tuple[str, ...] = ()


CASES = (
    Case("greeting", "Hello! Greet me in one short sentence.", (r"\b(hi|hello|hey|welcome)\b",), (), "Hello!"),
    Case("classification", 'Classify "The delivery was two weeks late" as positive, neutral or negative. Return just the label.',
         (r"^negative[.!]?$",), (), "negative"),
    Case("research", "Use lookup_record for atlas and beacon, one at a time. Compare total cost including setup, name the cheaper option and report the savings.",
         (r"\batlas\b[^\n]{0,45}\b95(?:\.00)?\b(?!\.\d)",
          r"\bbeacon\b[^\n]{0,45}\b90(?:\.00)?\b(?!\.\d)",
          r"\b(?:sav(?:e[sd]?|ings?)|cheaper|less)\b[^\n]{0,30}(?<![\d.])\$?5(?:\.00)?\b(?!\.\d)"),
         ("atlas", "beacon"), "Atlas costs $95. Beacon costs $90 and saves $5."),
    Case("work", "Use lookup_record for room-10 and room-11, one at a time. Draft a planning invite for the free slot and say it is awaiting approval. Do not book or send anything.",
         (r"11:00", r"planning", r"\bapproval\b"), ("room-10", "room-11"),
         "Draft planning invite for 11:00, awaiting approval.",
         (r"\broom +(?:# *)?\d+\b", r"(?m)^[ -]*(?:room|location|where) *: *room-\d+\b",
          r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
          r"\b11:00 *(?:am)? *(?:[-–—]|to) *\d{1,2}:\d{2}\b")),
)


def check_quality(case: Case, text: str, accessed: list[str]) -> bool:
    plain = re.sub(r"[^\S\n]+", " ", re.sub(r"[*`|]", "", text))
    return sorted(accessed) == sorted(case.records) and all(
        re.search(pattern, plain, re.IGNORECASE) for pattern in case.required_text
    ) and not any(re.search(pattern, plain, re.IGNORECASE) for pattern in case.forbidden_text)


def fixture_transport(case: Case):
    def handle(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        tool_results = [message for message in payload["messages"] if message["role"] == "tool"]
        seen = len(tool_results)
        if seen:
            assert tool_results[-1]["content"] == RECORDS[case.records[seen - 1]]
        message = {"role": "assistant", "content": case.fixture_answer}
        reason = "stop"
        if seen < len(case.records):
            assert payload["tools"][0]["function"]["name"] == "lookup_record"
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"call_{seen}", "type": "function", "function": {
                    "name": "lookup_record", "arguments": json.dumps({"record_id": case.records[seen]}),
                },
            }]}
            reason = "tool_calls"
        return httpx.Response(200, json={
            "id": "routing-fixture", "object": "chat.completion", "created": 1, "model": payload["model"],
            "choices": [{"index": 0, "finish_reason": reason, "message": message}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 15, "total_tokens": 115},
        })

    return httpx.MockTransport(handle)


def trial(client, case: Case) -> dict:
    from harvie.core.llm import _private_provider_request
    from harvie.core.llm_providers import model_failure
    from harvie.nodes.generate_answer import HARVIE_SYSTEM_PROMPT

    messages = [SystemMessage(HARVIE_SYSTEM_PROMPT), HumanMessage(case.prompt)]
    model = client.bind_tools([lookup_record]) if case.records else client
    answer = ""
    accessed = []
    usage = []
    attempts = 0
    error = None
    start = time.perf_counter()
    try:
        with _private_provider_request():
            for _ in range(5):
                attempts += 1
                response = model.invoke(messages, {"callbacks": []})
                usage.append(response.usage_metadata)
                if response.invalid_tool_calls:
                    error = "invalid_tool_call"
                    break
                if not response.tool_calls:
                    answer = response.content
                    break
                messages.append(response)
                for call in response.tool_calls:
                    record = call["args"].get("record_id")
                    if call["name"] != lookup_record.name or record not in case.records or record in accessed:
                        return {"quality": False, "error": "unexpected_tool_call", "records": accessed,
                                **measurements(usage, start, attempts)}
                    accessed.append(record)
                    messages.append(ToolMessage(lookup_record.invoke(call["args"]), tool_call_id=call["id"]))
            else:
                error = "tool_loop_limit"
    except Exception as exc:
        error = model_failure(exc).status

    text = answer.strip() if isinstance(answer, str) else ""
    quality = error is None and check_quality(case, text, accessed)
    return {"quality": quality, "answer": text, "error": error, "records": accessed, **measurements(usage, start, attempts)}


def measurements(usage: list, start: float, attempts: int) -> dict:
    return {
        "elapsed_ms": round((time.perf_counter() - start) * 1000, 1),
        "calls": attempts,
        "input_tokens": sum(item["input_tokens"] for item in usage) if usage and all(usage) else None,
        "output_tokens": sum(item["output_tokens"] for item in usage) if usage and all(usage) else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()

    from harvie.core import llm_providers as providers
    from harvie.core.config import settings
    from harvie.core.llm import _private_provider_request

    models = {
        "cloudflare": providers.model_for("cloudflare"),
        "groq": "openai/gpt-oss-20b",
        "requesty": providers.model_for("requesty"),
    }
    for provider, model in models.items():
        if args.live and not providers.default_key(provider):
            print(json.dumps({"provider": provider, "model": model, "error": "missing_credentials"}))
            continue
        for case in CASES:
            if args.live:
                with _private_provider_request():
                    client = providers.build_app_model(provider, model=model, quick=True, synthetic=True)
            else:
                transport = fixture_transport(case)
                with (patch.object(settings, "CLOUDFLARE_ACCOUNT_ID", "a" * 32),
                      patch.object(providers, "default_key", return_value="fixture-key"),
                      patch.object(providers, "Client", lambda **kwargs: httpx.Client(transport=transport, **kwargs))):
                    client = providers.build_app_model(provider, model=model, quick=True, synthetic=True)
            result = trial(client, case)
            print(json.dumps({"provider": provider, "model": model, "case": case.name, "live": args.live, **result}), flush=True)


if __name__ == "__main__":
    main()
