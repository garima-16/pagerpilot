"""Render one incident's trace as a single-page HTML timeline.

  python -m evals.timeline inc-20261207-205551-ae77 -o timeline.html   # reads COMMANDER_URL with ALERT_TOKEN
  python -m evals.timeline --file incident.json -o timeline.html       # a saved GET /incidents/{id} reply

Read-only: it calls GET /incidents/{id} and nothing else. Times are seconds from
the first trace event. The page is self-contained (no scripts, no external assets).
"""
from __future__ import annotations

import argparse
import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path

NODE = {  # label, colour class
    "load_memory": ("Memory", "mem"),
    "plan": ("Plan", "plan"),
    "investigate": ("Investigate", "inv"),
    "propose": ("Propose", "prop"),
    "approve": ("Approval", "appr"),
    "execute": ("Execute", "exec"),
    "verify": ("Verify", "ver"),
    "revise": ("Revise", "rev"),
    "remember": ("Remember", "mem"),
    "refused": ("Refused", "bad"),
}

CSS = """
:root { --ink:#1d2430; --muted:#5b6575; --line:#d9dee6; --bg:#f7f8fa; --card:#fff;
        --plan:#5b6cff; --inv:#0f8b8d; --prop:#8a5cf6; --appr:#d97706; --exec:#2563eb;
        --ver:#15803d; --rev:#64748b; --mem:#94a3b8; --bad:#dc2626; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
       font:15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 32px 24px 56px; }
h1 { font-size: 22px; margin: 0 0 4px; }
.sub { color: var(--muted); margin: 0 0 20px; }
.stats { display:flex; flex-wrap:wrap; gap:10px; margin-bottom: 28px; }
.stat { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:8px 14px; }
.stat b { display:block; font-size:18px; }
.stat span { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
.attempt { margin: 26px 0 10px; font-weight:600; color:var(--muted); font-size:13px;
           text-transform:uppercase; letter-spacing:.06em; }
ol { list-style:none; margin:0; padding:0; border-left: 2px solid var(--line); margin-left: 62px; }
li { position:relative; padding: 0 0 14px 22px; }
li::before { content:""; position:absolute; left:-7px; top:6px; width:12px; height:12px;
             border-radius:50%; background:var(--c); border:2px solid var(--bg); }
.t { position:absolute; left:-72px; top:1px; width:56px; text-align:right; color:var(--muted);
     font: 12px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace; }
.tag { display:inline-block; font-size:11px; font-weight:600; color:#fff; background:var(--c);
       border-radius:4px; padding:1px 7px; margin-right:8px; text-transform:uppercase; letter-spacing:.04em; }
.msg { font-weight:500; }
.detail { color:var(--muted); font-size:13px; margin-top:3px; }
code { font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; background:#eef1f5;
       border-radius:4px; padding:1px 5px; }
.plan{--c:var(--plan)} .inv{--c:var(--inv)} .prop{--c:var(--prop)} .appr{--c:var(--appr)}
.exec{--c:var(--exec)} .ver{--c:var(--ver)} .rev{--c:var(--rev)} .mem{--c:var(--mem)} .bad{--c:var(--bad)}
.state-resolved { color: var(--ver); } .state-escalated { color: var(--bad); }
footer { margin-top: 30px; color: var(--muted); font-size: 12px; }
"""


def _e(x) -> str:
    return html.escape(str(x))


def _detail(ev: dict) -> str:
    n = ev.get("node")
    parts: list[str] = []
    if n == "load_memory" and ev.get("past"):
        parts.append("past: " + ", ".join(f"<code>{_e(p)}</code>" for p in ev["past"]))
    if n == "plan" and ev.get("hypotheses"):
        parts.append("hypotheses, most likely first: " + " → ".join(_e(h) for h in ev["hypotheses"]))
    if n == "investigate":
        parts.append(f"confidence {_e(ev.get('confidence'))}, {_e(ev.get('rounds'))} retrieval round(s)")
        if ev.get("evidence"):
            parts.append("evidence: " + ", ".join(f"<code>{_e(x)}</code>" for x in ev["evidence"]))
        g = ev.get("guards") or {}
        flagged = [f"{k}={v}" for k, v in g.items() if v not in (0, None, [], "")]
        parts.append("guards: " + (_e(", ".join(flagged)) if flagged else "nothing flagged"))
    if n == "propose" and ev.get("hash"):
        parts.append(f"action hash <code>{_e(ev['hash'])}</code> (the approval is bound to it)")
    if n == "execute" and ev.get("result"):
        parts.append(f"now serving <code>{_e(ev['result'])}</code>")
    if n == "verify" and "error_rate" in ev:
        parts.append(f"error rate {_e(ev['error_rate'])}, p95 {_e(ev.get('latency_p95_ms'))} ms")
    if n == "refused":
        parts.append(_e(ev.get("reason", "")))
    return "".join(f'<div class="detail">{p}</div>' for p in parts)


def render(inc: dict) -> str:
    events = inc.get("events") or []
    t0 = float(events[0]["ts"]) if events else 0.0
    rows, attempt = [], 0
    for ev in events:
        n = ev.get("node", "")
        if n == "plan":
            attempt += 1
            rows.append(f'</ol><div class="attempt">Attempt {attempt}</div><ol>')
        label, cls = NODE.get(n, (n, "rev"))
        msg = ev.get("msg", "")
        if n == "verify" and msg == "STILL BROKEN":
            cls = "bad"
        rows.append(f'<li class="{cls}"><span class="t">+{float(ev["ts"]) - t0:5.1f}s</span>'
                    f'<span class="tag">{_e(label)}</span><span class="msg">{_e(msg)}</span>{_detail(ev)}</li>')
    state = inc.get("state", "?")
    tok = inc.get("tokens") or {}
    started = datetime.fromtimestamp(t0, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if events else "?"
    stats = [
        (f'<span class="state-{_e(state)}">{_e(state)}</span>', "outcome"),
        (_e(len(inc.get("attempts") or [])), "attempts"),
        (f"{_e(inc.get('seconds_to_resolve') or '–')} s", "alert to healthy"),
        (f"{_e(inc.get('approval_wait_s') or 0)} s", "waiting for approval"),
        (_e(inc.get("memory_hits", 0)), "past incidents used"),
        (f"{tok.get('input', 0):,} + {tok.get('output', 0):,}", "tokens in + out"),
    ]
    stat_html = "".join(f'<div class="stat"><b>{v}</b><span>{k}</span></div>' for v, k in stats)
    body = "".join(rows)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PagerPilot incident {_e(inc.get('incident_id'))}</title><style>{CSS}</style></head>
<body><main>
<h1>Incident <code>{_e(inc.get('incident_id'))}</code></h1>
<p class="sub">PagerPilot Commander trace, started {started}. Times are seconds from the first step.</p>
<div class="stats">{stat_html}</div>
<ol>{body}</ol>
<footer>Generated by <code>python -m evals.timeline</code> from <code>GET /incidents/{{id}}</code>.</footer>
</main></body></html>
""".replace("<ol></ol>", "")


def fetch(incident_id: str) -> dict:
    import httpx
    from investigator.llm import load_dotenv
    load_dotenv()
    url = os.environ.get("COMMANDER_URL", "http://127.0.0.1:8095").rstrip("/")
    r = httpx.get(f"{url}/incidents/{incident_id}",
                  headers={"X-Alert-Token": os.environ.get("ALERT_TOKEN", "local-alert")}, timeout=30)
    r.raise_for_status()
    return r.json()


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m evals.timeline")
    ap.add_argument("incident_id", nargs="?")
    ap.add_argument("--file", help="a saved GET /incidents/{id} reply instead of fetching")
    ap.add_argument("-o", "--out", help="output HTML (default: <incident_id>.html)")
    args = ap.parse_args()
    if not (args.incident_id or args.file):
        ap.error("give an incident id or --file")
    inc = json.loads(Path(args.file).read_text()) if args.file else fetch(args.incident_id)
    out = Path(args.out or f"{inc.get('incident_id', 'incident')}.html")
    out.write_text(render(inc))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
