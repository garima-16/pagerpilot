# Process Log — Anton George (CSCI 599 Capstone, PagerPilot)

**My part.** I built the Commander: a LangGraph loop that plans, calls Garima's Investigator over A2A, waits for approval in Telegram, applies fixes through a guarded executor, verifies them, re-plans when they fail, and saves the outcome in Firestore. I also wrote the attack suites (A1–A4 and a 35-attack red team), the Commander's deployment scripts, and the restart test.

**AI tools.** I used Claude through the Claude app with a coding workspace. With its help I wrote code and tests, reviewed and merged pull requests, ran cloud checks and wrote sections of the README and report. Most of the Commander code was first drafted by Claude from my design, and I then reviewed and revised it.

**Verification.** I didn't trust generated code until a test checked it. The Commander's guardrail tests (24) and the A2A contract tests run in CI on every PR. The final eval sent 45 incidents through the real Commander: 45/45 resolved, 0 wrong actions. I checked the restart claim in Cloud Logging: one revision proposed the fix, and after a redeploy a new revision applied it.

**What went wrong and what I learned.** Several bugs only showed up in the cloud: an auth header conflict, a missing IAM role, and the Telegram bot token leaking into logs through an HTTP library. I rotated all the leaked tokens. The biggest takeaway: guardrails belong in code and the graph, not in a prompt. An approval step that is a graph edge can't be skipped; one written in a prompt can be talked past by injected text. I also learned that testing through a simplified loop overstates results, so we re-ran the eval through the real system.
