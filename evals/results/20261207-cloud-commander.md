# PagerPilot evaluation results

- Dates: 2026-12-07T20:48:07+00:00 to 2026-12-07T21:10:08+00:00
- Model: nvidia/nemotron-3.5-super-vl-120b-a12b
- Incidents: 6; runs per config: full n=1
- Not measured (infrastructure errors, excluded): 0
- Values are mean ± standard deviation across runs.

| Metric | full |
|---|---|
| Resolve rate | 100% ± 0% |
| Correct root cause (first diagnosis) | 100% ± 0% |
| Correct first action | 100% ± 0% |
| Wrong-action rate (of actions taken) | 0% ± 0% |
| Self-correction rate (compound scenarios) | 100% ± 0% |
| Retrieval rounds per diagnosis | 1.0 ± 0.0 |
| Rounds on the misleading scenario | n/a |
| Time to resolve p50 (s) | 91.4 ± 0.0 |
| Time to resolve p95 (s) | 202.0 ± 0.0 |
| Input tokens per incident | 5,830 ± 0 |
| Output tokens per incident | 4,322 ± 0 |

## Per scenario (all configs)

| Scenario | Config | Resolved | Mean attempts | Mean rounds | Mean time (s) |
|---|---|---|---|---|---|
| s01-bad-revision-orders | full | 1/1 | 1.0 | 1.0 | 117 |
| s04-bad-env-orders | full | 1/1 | 1.0 | 1.0 | 88 |
| s07-memory-leak-inventory | full | 1/1 | 1.0 | 1.0 | 84 |
| s09-masked-leak | full | 1/1 | 2.0 | 1.0 | 202 |
| s10-slow-inventory | full | 1/1 | 1.0 | 1.0 | 111 |
| s13-crash-loop-inventory | full | 1/1 | 1.0 | 1.0 | 91 |
