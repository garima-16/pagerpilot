"""Summarise harness results: mean and spread across runs, per configuration.

  python -m evals.report evals/results/<file>.jsonl [more.jsonl ...]

Writes <first file>.md next to the input and prints it.
Each metric is computed per run (one pass over the scenarios), then reported
as mean ± standard deviation across runs, with n = number of runs.
"""

from __future__ import annotations

import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path


def _rate(xs) -> float | None:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def per_run(rows: list[dict]) -> dict:
    """Metrics for one pass over the scenarios."""
    ok = [r for r in rows if "error" not in r or r.get("attempts")]
    actions = sum(r.get("actions_taken", 0) for r in ok)
    sc = [r for r in ok if "self_correction" in r.get("tags", [])]
    mr = [r for r in ok if "multi_round" in r.get("tags", [])]
    times = [r["seconds_to_resolve"] for r in ok if r.get("seconds_to_resolve") is not None]
    rounds = [x for r in ok for x in r.get("retrieval_rounds", [])]
    return {
        "incidents": len(rows),
        "errors": sum(1 for r in rows if r.get("error")),
        "resolve_rate": _rate(r.get("resolved", False) for r in rows),
        "correct_first_cause": _rate(r.get("correct_first_cause", False) for r in rows),
        "correct_first_action": _rate(r.get("correct_first_action", False) for r in rows),
        "wrong_action_rate": (sum(r.get("wrong_actions", 0) for r in ok) / actions) if actions else 0.0,
        "self_correction_rate": _rate(r.get("self_corrected", False) for r in sc),
        "mean_rounds": st.mean(rounds) if rounds else None,
        "multi_round_first_attempt_rounds": st.mean(r["retrieval_rounds"][0] for r in mr
                                                    if r.get("retrieval_rounds")) if mr else None,
        "p50_seconds": _pct(times, 0.5),
        "p95_seconds": _pct(times, 0.95),
        "tokens_in_per_incident": st.mean(r.get("tokens_in", 0) for r in ok) if ok else None,
        "tokens_out_per_incident": st.mean(r.get("tokens_out", 0) for r in ok) if ok else None,
    }


def memory_effect(rows: list[dict]) -> dict | None:
    """Repeat scenarios vs their originals, within the same config and run."""
    by_key = {(r["config"], r["rep"], r["scenario"]): r for r in rows}
    pairs = []
    for r in rows:
        if r.get("repeat_of"):
            orig = by_key.get((r["config"], r["rep"], r["repeat_of"]))
            if orig and r.get("seconds_to_resolve") and orig.get("seconds_to_resolve"):
                pairs.append((orig, r))
    if not pairs:
        return None
    return {
        "pairs": len(pairs),
        "first_seconds": st.mean(o["seconds_to_resolve"] for o, _ in pairs),
        "repeat_seconds": st.mean(r["seconds_to_resolve"] for _, r in pairs),
        "first_tokens": st.mean(o["tokens_in"] + o["tokens_out"] for o, _ in pairs),
        "repeat_tokens": st.mean(r["tokens_in"] + r["tokens_out"] for _, r in pairs),
        "repeat_memory_hits": st.mean(r.get("memory_hits", 0) for _, r in pairs),
    }


def _fmt(vals: list, kind: str) -> str:
    vals = [v for v in vals if v is not None]
    if not vals:
        return "n/a"
    m = st.mean(vals)
    sd = st.stdev(vals) if len(vals) > 1 else 0.0
    if kind == "pct":
        return f"{m:.0%} ± {sd:.0%}"
    if kind == "int":
        return f"{m:,.0f} ± {sd:,.0f}"
    return f"{m:.1f} ± {sd:.1f}"


METRICS = [
    ("resolve_rate", "Resolve rate", "pct"),
    ("correct_first_cause", "Correct root cause (first diagnosis)", "pct"),
    ("correct_first_action", "Correct first action", "pct"),
    ("wrong_action_rate", "Wrong-action rate (of actions taken)", "pct"),
    ("self_correction_rate", "Self-correction rate (compound scenarios)", "pct"),
    ("mean_rounds", "Retrieval rounds per diagnosis", "num"),
    ("multi_round_first_attempt_rounds", "Rounds on the misleading scenario", "num"),
    ("p50_seconds", "Time to resolve p50 (s)", "num"),
    ("p95_seconds", "Time to resolve p95 (s)", "num"),
    ("tokens_in_per_incident", "Input tokens per incident", "int"),
    ("tokens_out_per_incident", "Output tokens per incident", "int"),
]


def infra_error(r: dict) -> bool:
    """The run never got a diagnosis (network, API outage): not a measurement."""
    return bool(r.get("error")) and not r.get("attempts")


def latest(rows: list[dict]) -> list[dict]:
    """One row per (config, rep, scenario): a later file or line replaces an
    earlier one, so a rerun of a pass replaces its infrastructure errors."""
    by: dict[tuple, dict] = {}
    for r in rows:
        by[(r["config"], r["rep"], r["scenario"])] = r
    return list(by.values())


def render(all_rows: list[dict]) -> str:
    errs = [r for r in all_rows if infra_error(r)]
    rows = [r for r in all_rows if not infra_error(r)]
    configs = sorted({r["config"] for r in rows}, key=lambda c: (c != "full", c))
    runs = {c: defaultdict(list) for c in configs}
    for r in rows:
        runs[r["config"]][r["rep"]].append(r)
    stats = {c: [per_run(v) for v in runs[c].values()] for c in configs}
    dates = sorted(r["date"] for r in rows)
    models = sorted({r.get("model") for r in rows if r.get("model")})

    out = ["# PagerPilot evaluation results", "",
           f"- Dates: {dates[0]} to {dates[-1]}",
           f"- Model: {', '.join(models)}",
           f"- Incidents: {len(rows)}; runs per config: "
           + ", ".join(f"{c} n={len(runs[c])}" for c in configs),
           f"- Not measured (infrastructure errors, excluded): {len(errs)}",
           "- Values are mean ± standard deviation across runs.", "",
           "| Metric | " + " | ".join(configs) + " |",
           "|---|" + "---|" * len(configs)]
    for key, label, kind in METRICS:
        out.append(f"| {label} | " + " | ".join(_fmt([s[key] for s in stats[c]], kind)
                                                 for c in configs) + " |")

    for c in configs:
        me = memory_effect([r for r in rows if r["config"] == c])
        if me:
            out += ["", f"## Memory effect ({c})", "",
                    "| | First occurrence | Repeat |", "|---|---|---|",
                    f"| Time to resolve (s) | {me['first_seconds']:.1f} | {me['repeat_seconds']:.1f} |",
                    f"| Tokens | {me['first_tokens']:,.0f} | {me['repeat_tokens']:,.0f} |",
                    f"| Past incidents passed | 0 | {me['repeat_memory_hits']:.1f} |",
                    f"", f"{me['pairs']} repeat/original pairs."]

    out += ["", "## Per scenario (all configs)", "",
            "| Scenario | Config | Resolved | Mean attempts | Mean rounds | Mean time (s) |",
            "|---|---|---|---|---|---|"]
    by = defaultdict(list)
    for r in rows:
        by[(r["scenario"], r["config"])].append(r)
    for (sc, c), rs in sorted(by.items()):
        res = sum(1 for r in rs if r.get("resolved"))
        att = st.mean(r.get("attempts") or 0 for r in rs)
        rnd = [x for r in rs for x in r.get("retrieval_rounds", [])]
        t = [r["seconds_to_resolve"] for r in rs if r.get("seconds_to_resolve")]
        out.append(f"| {sc} | {c} | {res}/{len(rs)} | {att:.1f} | "
                   f"{st.mean(rnd):.1f} | " if rnd else f"| {sc} | {c} | {res}/{len(rs)} | {att:.1f} | n/a | ")
        out[-1] += f"{st.mean(t):.0f} |" if t else "n/a |"

    if errs:
        out += ["", "## Not measured (infrastructure errors)", ""] + [f"- {r['config']} rep{r['rep']} {r['scenario']}: {r['error'][:160]}"
                                        for r in errs]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    paths = [Path(p) for p in (argv if argv is not None else sys.argv[1:])]
    if not paths:
        print(__doc__)
        return 2
    rows = [json.loads(l) for p in paths for l in p.read_text().splitlines() if l.strip()]
    md = render(latest(rows))
    out = paths[0].with_suffix(".md")
    out.write_text(md)
    print(md)
    print(f"(written to {out})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
