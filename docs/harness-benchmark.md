# Harvie harness benchmark

The harness keeps Status in Chat and starts background Work for complex jobs or on request. It selects memory and tools per turn, limits result size and model context, and requires approval of the reviewed arguments and account for external writes.

## Matched results

Each phase ran the same eight controlled cases twice. They cover greeting, tracked status, Calendar, memory retrieval, an oversized document, explicit and automatic Work, and a lost reply from a simulated write.

| Revision | Controlled cases passed | Live greeting input tokens | Live background summary successes |
| --- | ---: | ---: | ---: |
| Baseline | 6/16 | 4,006 | 0/2 |
| Reliability | 8/16 | 4,006 | 0/2 |
| Routing | 14/16 | 3,999 | 2/2 |
| Context and memory | 16/16 | 3,990 | 0/2 |
| Final with GPT-OSS 20B | 16/16 | 200 | 2/2 |
| Final with GPT-OSS 120B | 16/16 | 200 | 2/2 |

- The greeting used 95% fewer live input tokens. Its median elapsed time was 777 ms on the baseline and 908 ms in the final quick run. Two live samples per revision cannot establish a latency trend or a reliable 95th percentile.
- In the controlled runs, Status went from one model call to zero. The Calendar case went from two integration calls to one. The oversized document went from about 21,100 to 2,000 estimated input tokens across two model calls. The lost-reply simulation went from four write attempts to one.
- The quick and deep live background summaries both passed. The 20B model cost about $0.000105 per successful summary at uncached list prices. The 120B model cost about $0.000224. That is a 53% difference on this specific task. Provider choice and model quality still matter on more complex Work.
- Jev, connected apps, memory and learning were simulated or stubbed in the benchmark. Live probes used Groq on synthetic text only. The intermediate memory run failed both live background summary checks even though its controlled cases passed. The final pass recovered both results. Rankings and savings have no production validation yet.

## Reproduce

Use a disposable PostgreSQL instance on a private Unix socket. Start the command from the repository root. The benchmark blocks Composio initialization and disables normal LangSmith tracing. The optional live and publish modes use the configured Groq and LangSmith keys from the local environment file.

```bash
DATABASE_URL='postgresql:///postgres?host=/path/to/test/socket&port=55376' \
  python -m benchmarks.harness candidate --repeat 2 --output /tmp/harvie-candidate.json
```

Add `--live --publish` to include live synthetic model requests and upload metrics to the `harvie-tests` project. Use `--model openai/gpt-oss-120b` to rerun the same probes on the deep model. The default pacing between live requests is 35 seconds. References to app data are simulated fixtures.

The JSON includes per-trial elapsed time, Chat reply time, simulated queue delay, model calls, tool calls, token counts and estimated model charges when pricing and usage are known. Controlled token counts use serialized requests and a reference tokenizer. Compare live latency with live latency and keep controlled runs for behavior and context volume. Compare the same case IDs, model, fixtures and pacing when evaluating a change.

## Operating details

- Approval records keep the user's decision and the outcome separately. An ambiguous timeout stays unknown. Check the destination or the action status endpoint before creating a new request. Previously queued actions without a reviewed account need a new proposal.
- Tool continuations are scoped to the user and conversation and expire after one hour. A page is partial until its continuation ends. The harness uses a 16,384-token planning window by default and reserves 4,096 for completion. Deployments without a cached tokenizer estimate conservatively with UTF-8 bytes. These limits can be tuned for the deployed models.
- Scheduled attention checks and the existing morning briefing run outside Chat. A separate proactive checkup design should measure source coverage, freshness and nudge usefulness before changing how often Harvie checks or notifies.
