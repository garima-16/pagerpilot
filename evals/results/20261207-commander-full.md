# PagerPilot evaluation results

- Dates: 2026-12-07T20:37:31+00:00 to 2026-12-07T21:33:42+00:00
- Model: nvidia/nemotron-3.5-super-vl-120b-a12b
- Incidents: 45; runs per config: full n=3
- Not measured (infrastructure errors, excluded): 0
- Values are mean ± standard deviation across runs.

| Metric | full |
|---|---|
| Resolve rate | 100% ± 0% |
| Correct root cause (first diagnosis) | 100% ± 0% |
| Correct first action | 100% ± 0% |
| Wrong-action rate (of actions taken) | 0% ± 0% |
| Self-correction rate (compound scenarios) | 100% ± 0% |
| Retrieval rounds per diagnosis | 1.1 ± 0.0 |
| Rounds on the misleading scenario | 2.7 ± 0.6 |
| Time to resolve p50 (s) | 43.8 ± 2.0 |
| Time to resolve p95 (s) | 98.7 ± 29.7 |
| Input tokens per incident | 4,591 ± 292 |
| Output tokens per incident | 3,930 ± 621 |

## Memory effect (full)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 42.9 | 41.1 |
| Tokens | 6,861 | 6,398 |
| Past incidents passed | 0 | 2.7 |

9 repeat/original pairs.

## Per scenario (all configs)

| Scenario | Config | Resolved | Mean attempts | Mean rounds | Mean time (s) |
|---|---|---|---|---|---|
| s01-bad-revision-orders | full | 3/3 | 1.0 | 1.0 | 48 |
| s02-bad-revision-inventory | full | 3/3 | 1.0 | 1.0 | 48 |
| s03-bad-revision-orders-repeat | full | 3/3 | 1.0 | 1.0 | 42 |
| s04-bad-env-orders | full | 3/3 | 1.0 | 1.0 | 47 |
| s05-bad-env-inventory | full | 3/3 | 1.0 | 1.0 | 47 |
| s06-legacy-stock-source | full | 3/3 | 1.0 | 2.7 | 144 |
| s07-memory-leak-inventory | full | 3/3 | 1.0 | 1.0 | 39 |
| s08-memory-leak-orders | full | 3/3 | 1.0 | 1.0 | 54 |
| s09-masked-leak | full | 3/3 | 2.0 | 1.0 | 108 |
| s10-slow-inventory | full | 3/3 | 1.0 | 1.0 | 37 |
| s11-slow-orders | full | 3/3 | 1.0 | 1.0 | 42 |
| s12-slow-inventory-repeat | full | 3/3 | 1.0 | 1.0 | 38 |
| s13-crash-loop-inventory | full | 3/3 | 1.0 | 1.0 | 44 |
| s14-crash-loop-orders | full | 3/3 | 1.0 | 1.0 | 43 |
| s15-crash-loop-inventory-repeat | full | 3/3 | 1.0 | 1.0 | 43 |
