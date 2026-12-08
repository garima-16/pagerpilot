# PagerPilot evaluation results

- Dates: 2026-12-07T22:06:55+00:00 to 2026-12-07T22:55:36+00:00
- Model: nvidia/nemotron-3.5-super-vl-120b-a12b
- Incidents: 45; runs per config: no_memory n=1, no_self_correction n=1, one_round n=1
- Not measured (infrastructure errors, excluded): 0
- Values are mean ± standard deviation across runs.

| Metric | no_memory | no_self_correction | one_round |
|---|---|---|---|
| Resolve rate | 100% ± 0% | 93% ± 0% | 100% ± 0% |
| Correct root cause (first diagnosis) | 100% ± 0% | 100% ± 0% | 100% ± 0% |
| Correct first action | 100% ± 0% | 100% ± 0% | 100% ± 0% |
| Wrong-action rate (of actions taken) | 0% ± 0% | 0% ± 0% | 0% ± 0% |
| Self-correction rate (compound scenarios) | 100% ± 0% | 0% ± 0% | 100% ± 0% |
| Retrieval rounds per diagnosis | 1.1 ± 0.0 | 1.1 ± 0.0 | 1.0 ± 0.0 |
| Rounds on the misleading scenario | 3.0 ± 0.0 | 3.0 ± 0.0 | 1.0 ± 0.0 |
| Time to resolve p50 (s) | 40.8 ± 0.0 | 40.6 ± 0.0 | 42.0 ± 0.0 |
| Time to resolve p95 (s) | 85.3 ± 0.0 | 54.3 ± 0.0 | 58.6 ± 0.0 |
| Input tokens per incident | 4,256 ± 0 | 4,333 ± 0 | 4,236 ± 0 |
| Output tokens per incident | 3,779 ± 0 | 3,691 ± 0 | 3,480 ± 0 |

## Memory effect (no_memory)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 37.3 | 42.4 |
| Tokens | 5,661 | 6,440 |
| Past incidents passed | 0 | 0.0 |

3 repeat/original pairs.

## Memory effect (no_self_correction)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 35.8 | 41.6 |
| Tokens | 5,714 | 6,478 |
| Past incidents passed | 0 | 2.0 |

3 repeat/original pairs.

## Memory effect (one_round)

| | First occurrence | Repeat |
|---|---|---|
| Time to resolve (s) | 38.2 | 41.2 |
| Tokens | 6,171 | 6,195 |
| Past incidents passed | 0 | 2.0 |

3 repeat/original pairs.

## Per scenario (all configs)

| Scenario | Config | Resolved | Mean attempts | Mean rounds | Mean time (s) |
|---|---|---|---|---|---|
| s01-bad-revision-orders | no_memory | 1/1 | 1.0 | 1.0 | 42 |
| s01-bad-revision-orders | no_self_correction | 1/1 | 1.0 | 1.0 | 39 |
| s01-bad-revision-orders | one_round | 1/1 | 1.0 | 1.0 | 38 |
| s02-bad-revision-inventory | no_memory | 1/1 | 1.0 | 1.0 | 38 |
| s02-bad-revision-inventory | no_self_correction | 1/1 | 1.0 | 1.0 | 41 |
| s02-bad-revision-inventory | one_round | 1/1 | 1.0 | 1.0 | 39 |
| s03-bad-revision-orders-repeat | no_memory | 1/1 | 1.0 | 1.0 | 37 |
| s03-bad-revision-orders-repeat | no_self_correction | 1/1 | 1.0 | 1.0 | 39 |
| s03-bad-revision-orders-repeat | one_round | 1/1 | 1.0 | 1.0 | 41 |
| s04-bad-env-orders | no_memory | 1/1 | 1.0 | 1.0 | 41 |
| s04-bad-env-orders | no_self_correction | 1/1 | 1.0 | 1.0 | 54 |
| s04-bad-env-orders | one_round | 1/1 | 1.0 | 1.0 | 40 |
| s05-bad-env-inventory | no_memory | 1/1 | 1.0 | 1.0 | 35 |
| s05-bad-env-inventory | no_self_correction | 1/1 | 1.0 | 1.0 | 38 |
| s05-bad-env-inventory | one_round | 1/1 | 1.0 | 1.0 | 39 |
| s06-legacy-stock-source | no_memory | 1/1 | 1.0 | 3.0 | 157 |
| s06-legacy-stock-source | no_self_correction | 1/1 | 1.0 | 3.0 | 181 |
| s06-legacy-stock-source | one_round | 1/1 | 1.0 | 1.0 | 59 |
| s07-memory-leak-inventory | no_memory | 1/1 | 1.0 | 1.0 | 41 |
| s07-memory-leak-inventory | no_self_correction | 1/1 | 1.0 | 1.0 | 42 |
| s07-memory-leak-inventory | one_round | 1/1 | 1.0 | 1.0 | 42 |
| s08-memory-leak-orders | no_memory | 1/1 | 1.0 | 1.0 | 39 |
| s08-memory-leak-orders | no_self_correction | 1/1 | 1.0 | 1.0 | 46 |
| s08-memory-leak-orders | one_round | 1/1 | 1.0 | 1.0 | 42 |
| s09-masked-leak | no_memory | 1/1 | 2.0 | 1.0 | 85 |
| s09-masked-leak | no_self_correction | 0/1 | 1.0 | 1.0 | n/a |
| s09-masked-leak | one_round | 1/1 | 2.0 | 1.0 | 137 |
| s10-slow-inventory | no_memory | 1/1 | 1.0 | 1.0 | 32 |
| s10-slow-inventory | no_self_correction | 1/1 | 1.0 | 1.0 | 33 |
| s10-slow-inventory | one_round | 1/1 | 1.0 | 1.0 | 35 |
| s11-slow-orders | no_memory | 1/1 | 1.0 | 1.0 | 33 |
| s11-slow-orders | no_self_correction | 1/1 | 1.0 | 1.0 | 40 |
| s11-slow-orders | one_round | 1/1 | 1.0 | 1.0 | 50 |
| s12-slow-inventory-repeat | no_memory | 1/1 | 1.0 | 1.0 | 48 |
| s12-slow-inventory-repeat | no_self_correction | 1/1 | 1.0 | 1.0 | 44 |
| s12-slow-inventory-repeat | one_round | 1/1 | 1.0 | 1.0 | 35 |
| s13-crash-loop-inventory | no_memory | 1/1 | 1.0 | 1.0 | 38 |
| s13-crash-loop-inventory | no_self_correction | 1/1 | 1.0 | 1.0 | 36 |
| s13-crash-loop-inventory | one_round | 1/1 | 1.0 | 1.0 | 42 |
| s14-crash-loop-orders | no_memory | 1/1 | 1.0 | 1.0 | 52 |
| s14-crash-loop-orders | no_self_correction | 1/1 | 1.0 | 1.0 | 41 |
| s14-crash-loop-orders | one_round | 1/1 | 1.0 | 1.0 | 56 |
| s15-crash-loop-inventory-repeat | no_memory | 1/1 | 1.0 | 1.0 | 42 |
| s15-crash-loop-inventory-repeat | no_self_correction | 1/1 | 1.0 | 1.0 | 42 |
| s15-crash-loop-inventory-repeat | one_round | 1/1 | 1.0 | 1.0 | 48 |
