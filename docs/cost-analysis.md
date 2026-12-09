# Cost analysis

Two numbers the assignment asks for: LLM tokens per session (here, per incident) and
deployment cost per week. Tokens are measured; prices are list prices checked on
2026-12-08 and marked as estimates where exact billing is not available to us.

## LLM tokens per incident (measured)

Every incident record in `evals/results/` carries `tokens_in` and `tokens_out`: the
Commander's planner call plus every Investigator round, summed by the graph
(`commander/graph.py`, `IncidentState.tokens_in/out`). Model:
`nvidia/nemotron-3.5-super-vl-120b-a12b`.

| Run | Incidents | Input (mean) | Output (mean) | Total (mean) | Total (p50) | Total (max) |
|---|---|---|---|---|---|---|
| Real Commander, local, 2026-12-07 ([`commander-full`](../evals/results/20261207-commander-full.jsonl)) | 45 | 4,591 | 3,930 | 8,521 | 6,761 | 29,054 |
| Real Commander, Cloud Run, 2026-12-07 ([`cloud-commander`](../evals/results/20261207-cloud-commander.jsonl)) | 6 | 5,830 | 4,322 | 10,152 | 8,771 | 18,777 |
| Held-out test, 2026-12-07 ([`commander-holdout`](../evals/results/20261207-commander-holdout.jsonl)) | 15 | 27,751 | 21,409 | 49,160 | 72,075 | 88,852 |

What drives the number:

- **A typical incident is about 6–7k tokens**: one planner call and one or two retrieval rounds.
- **Hard diagnosis costs 2–4×.** s06 (the cause sits on a different service than the
  errors) used 12.7k–29k tokens, because it averaged 2.7 retrieval rounds.
- **Self-correction costs a second pass.** s09 (a bad setting hiding a memory leak) used about 16k tokens.
- **Escalating incidents are the most expensive.** In the held-out test most incidents
  used all 3 attempts before escalating, which is why the mean is 49k.
  `MAX_ATTEMPTS` is the cost cap as well as the safety cap.

## LLM cost

We used **NVIDIA NIM developer endpoints, which are free** for prototyping and testing
(assignment §3), so the actual LLM bill for this project was **$0**.

For a paid deployment of the same model, we used a hosted list price of **$0.20 per 1M
input and $0.50 per 1M output tokens** (Baseten, Nemotron 3.5 Super VL 120B A12B, via
cloudprice.net, checked 2026-12-08):

| Per incident | Cost |
|---|---|
| Typical (local mean, 4.6k in / 3.9k out) | **$0.0029** |
| Cloud Run mean | $0.0033 |
| Held-out mean (mostly 3 attempts, then escalate) | $0.016 |
| Worst incident seen (88.9k tokens) | about $0.03 |
| The whole 45-incident eval | $0.13 |

## Deployment cost per week (estimate)

Cloud Run us-central1 list prices (cloud.google.com/run/pricing, checked 2026-12-08):
instance-based billing $0.000018 per vCPU-second and $0.000002 per GiB-second;
request-based billing $0.000024 per vCPU-second and $0.0000025 per GiB-second.

| Component | Configuration ([`deploy/`](../deploy)) | Per week |
|---|---|---|
| `pp-commander` | 1 vCPU, 1 GiB, `--min-instances 1 --no-cpu-throttling` (always on) | 604,800 s × ($0.000018 + $0.000002) = **$12.10**; about $10.88 after the free tier's weekly share |
| `pp-investigator` | 1 vCPU, 1 GiB, scale to zero, request-billed | about 60 s active per incident → $0.0016 per incident |
| LLM (paid-equivalent) | see above | $0.0029 per incident |
| Firestore, Secret Manager, Artifact Registry, Logging | a few documents per incident, 8 secrets, 2 images | not metered separately; estimated under $1/week, mostly within free tiers |
| `pp-frontend`, `pp-orders`, `pp-inventory` | 256 MiB, scale to zero | the system being watched, not PagerPilot's cost |

| Load | Commander | Investigator | LLM (typical) | LLM (held-out rate) | **Total** |
|---|---|---|---|---|---|
| 5 incidents/day (35/week) | $12.10 | $0.06 | $0.10 | $0.57 | **≈ $12–13 / week** |
| 50 incidents/day (350/week) | $12.10 | $0.56 | $1.01 | $5.69 | **≈ $14–18 / week** |

**About 90% of the cost is the always-on Commander, not the model.** It runs with
`--min-instances 1 --no-cpu-throttling` because the `/alert` handler returns 202 and runs the
graph in a background task (`commander/main.py`, `alert()`). That background work needs
CPU after the response has gone out, and Telegram's webhook should not wait on a cold start.

The cheaper design is possible because incident state already lives in Firestore
(checkpoints and memory), not in the process. The Commander could scale to zero and use
Cloud Tasks to wake it for each graph step. That would cut the weekly bill to about $1–7,
at the cost of a cold start on each approval tap. This is listed under future work.
