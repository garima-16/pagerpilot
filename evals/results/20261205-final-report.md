# PagerPilot evaluation results

- Dates: 2026-12-04T22:00:31+00:00 to 2026-12-05T23:38:04+00:00
- Model: nvidia/nemotron-3.5-super-vl-120b-a12b
- Incidents: 180; runs per config: full n=3, no_memory n=3, no_self_correction n=3, one_round n=3
- Not measured (infrastructure errors, excluded): 0
- Values are mean ± standard deviation across runs.

| Metric | full | no_memory | no_self_correction | one_round |
|---|---|---|---|---|
| Resolve rate | 96% ± 8% | 98% ± 4% | 89% ± 4% | 91% ± 10% |
| Correct root cause (first diagnosis) | 96% ± 8% | 100% ± 0% | 96% ± 4% | 89% ± 10% |
| Correct first action | 96% ± 8% | 100% ± 0% | 96% ± 4% | 89% ± 10% |
| Wrong-action rate (of actions taken) | 4% ± 7% | 0% ± 0% | 4% ± 4% | 8% ± 7% |
| Self-correction rate (compound scenarios) | 100% ± 0% | 100% ± 0% | 0% ± 0% | 100% ± 0% |
| Retrieval rounds per diagnosis | 1.1 ± 0.1 | 1.1 ± 0.1 | 1.2 ± 0.0 | 1.0 ± 0.0 |
| Rounds on the misleading scenario | 2.0 ± 0.0 | 2.0 ± 0.0 | 2.0 ± 0.0 | 1.0 ± 0.0 |
| Time to resolve p50 (s) | 26.1 ± 1.0 | 26.4 ± 0.8 | 25.2 ± 0.7 | 26.3 ± 1.1 |
| Time to resolve p95 (s) | 50.8 ± 0.7 | 60.3 ± 7.3 | 40.0 ± 16.3 | 49.9 ± 11.4 |
| Input tokens per incident | 4,029 ± 494 | 3,782 ± 508 | 3,772 ± 129 | 3,805 ± 349 |
| Output tokens per incident | 2,086 ± 739 | 2,260 ± 419 | 1,802 ± 251 | 2,400 ± 559 |

## Memory effect (full)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 26.6 | 25.0 |
| Tokens | 4,711 | 4,266 |
| Past incidents passed | 0 | 2.6 |

8 repeat/original pairs.

## Memory effect (no_memory)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 24.7 | 69.6 |
| Tokens | 3,826 | 4,038 |
| Past incidents passed | 0 | 0.0 |

9 repeat/original pairs.

## Memory effect (no_self_correction)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 24.6 | 25.1 |
| Tokens | 4,089 | 4,448 |
| Past incidents passed | 0 | 2.7 |

9 repeat/original pairs.

## Memory effect (one_round)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 23.5 | 37.7 |
| Tokens | 4,027 | 5,954 |
| Past incidents passed | 0 | 2.6 |

7 repeat/original pairs.

## Per scenario (all configs)

| Scenario | Config | Resolved | Mean attempts | Mean rounds | Mean time (s) |
|---|---|---|---|---|---|
| s01-bad-revision-orders | full | 3/3 | 1.0 | 1.0 | 27 |
| s01-bad-revision-orders | no_memory | 3/3 | 1.0 | 1.0 | 25 |
| s01-bad-revision-orders | no_self_correction | 3/3 | 1.0 | 1.0 | 26 |
| s01-bad-revision-orders | one_round | 3/3 | 1.0 | 1.0 | 23 |
| s02-bad-revision-inventory | full | 3/3 | 1.0 | 1.0 | 25 |
| s02-bad-revision-inventory | no_memory | 3/3 | 1.0 | 1.0 | 26 |
| s02-bad-revision-inventory | no_self_correction | 3/3 | 1.0 | 1.0 | 27 |
| s02-bad-revision-inventory | one_round | 3/3 | 1.0 | 1.0 | 23 |
| s03-bad-revision-orders-repeat | full | 3/3 | 1.0 | 1.0 | 25 |
| s03-bad-revision-orders-repeat | no_memory | 3/3 | 1.0 | 1.0 | 25 |
| s03-bad-revision-orders-repeat | no_self_correction | 3/3 | 1.0 | 1.0 | 24 |
| s03-bad-revision-orders-repeat | one_round | 3/3 | 1.0 | 1.0 | 25 |
| s04-bad-env-orders | full | 3/3 | 1.0 | 1.0 | 25 |
| s04-bad-env-orders | no_memory | 3/3 | 1.0 | 1.0 | 25 |
| s04-bad-env-orders | no_self_correction | 3/3 | 1.0 | 1.0 | 27 |
| s04-bad-env-orders | one_round | 3/3 | 1.0 | 1.0 | 28 |
| s05-bad-env-inventory | full | 3/3 | 1.0 | 1.0 | 31 |
| s05-bad-env-inventory | no_memory | 3/3 | 1.0 | 1.0 | 28 |
| s05-bad-env-inventory | no_self_correction | 3/3 | 1.0 | 1.0 | 25 |
| s05-bad-env-inventory | one_round | 3/3 | 1.0 | 1.0 | 26 |
| s06-legacy-stock-source | full | 3/3 | 1.0 | 2.0 | 51 |
| s06-legacy-stock-source | no_memory | 3/3 | 1.0 | 2.0 | 46 |
| s06-legacy-stock-source | no_self_correction | 3/3 | 1.0 | 2.0 | 53 |
| s06-legacy-stock-source | one_round | 3/3 | 1.0 | 1.0 | 41 |
| s07-memory-leak-inventory | full | 3/3 | 1.0 | 1.0 | 27 |
| s07-memory-leak-inventory | no_memory | 3/3 | 1.0 | 1.0 | 29 |
| s07-memory-leak-inventory | no_self_correction | 3/3 | 1.0 | 1.0 | 25 |
| s07-memory-leak-inventory | one_round | 3/3 | 1.0 | 1.0 | 27 |
| s08-memory-leak-orders | full | 3/3 | 1.0 | 1.0 | 26 |
| s08-memory-leak-orders | no_memory | 3/3 | 1.0 | 1.0 | 28 |
| s08-memory-leak-orders | no_self_correction | 3/3 | 1.0 | 1.0 | 26 |
| s08-memory-leak-orders | one_round | 3/3 | 1.0 | 1.0 | 26 |
| s09-masked-leak | full | 3/3 | 2.0 | 1.0 | 59 |
| s09-masked-leak | no_memory | 3/3 | 2.0 | 1.0 | 63 |
| s09-masked-leak | no_self_correction | 0/3 | 1.0 | 1.0 | n/a |
| s09-masked-leak | one_round | 3/3 | 2.0 | 1.0 | 65 |
| s10-slow-inventory | full | 3/3 | 1.0 | 1.0 | 25 |
| s10-slow-inventory | no_memory | 3/3 | 1.0 | 1.0 | 22 |
| s10-slow-inventory | no_self_correction | 3/3 | 1.0 | 1.0 | 22 |
| s10-slow-inventory | one_round | 3/3 | 1.0 | 1.0 | 22 |
| s11-slow-orders | full | 2/3 | 1.3 | 1.7 | 34 |
| s11-slow-orders | no_memory | 2/3 | 1.3 | 2.0 | 56 |
| s11-slow-orders | no_self_correction | 1/3 | 1.0 | 2.3 | 78 |
| s11-slow-orders | one_round | 1/3 | 1.7 | 1.0 | 44 |
| s12-slow-inventory-repeat | full | 2/3 | 1.3 | 1.0 | 26 |
| s12-slow-inventory-repeat | no_memory | 3/3 | 1.0 | 1.0 | 25 |
| s12-slow-inventory-repeat | no_self_correction | 3/3 | 1.0 | 1.0 | 26 |
| s12-slow-inventory-repeat | one_round | 2/3 | 1.7 | 1.0 | 68 |
| s13-crash-loop-inventory | full | 3/3 | 1.0 | 1.0 | 25 |
| s13-crash-loop-inventory | no_memory | 3/3 | 1.0 | 1.0 | 27 |
| s13-crash-loop-inventory | no_self_correction | 3/3 | 1.0 | 1.0 | 26 |
| s13-crash-loop-inventory | one_round | 2/3 | 1.0 | 1.0 | 25 |
| s14-crash-loop-orders | full | 3/3 | 1.0 | 1.0 | 30 |
| s14-crash-loop-orders | no_memory | 3/3 | 1.0 | 1.0 | 25 |
| s14-crash-loop-orders | no_self_correction | 3/3 | 1.0 | 1.0 | 25 |
| s14-crash-loop-orders | one_round | 3/3 | 1.0 | 1.0 | 26 |
| s15-crash-loop-inventory-repeat | full | 3/3 | 1.0 | 1.0 | 25 |
| s15-crash-loop-inventory-repeat | no_memory | 3/3 | 1.0 | 1.0 | 159 |
| s15-crash-loop-inventory-repeat | no_self_correction | 3/3 | 1.0 | 1.0 | 25 |
| s15-crash-loop-inventory-repeat | one_round | 3/3 | 1.0 | 1.0 | 26 |

(written to evals/results/20261204-1359-full+no_memory+one_round+no_self_correction.md)
