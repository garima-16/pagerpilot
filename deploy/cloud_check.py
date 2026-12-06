"""End-to-end check on Cloud Run: break a demo service, then ask the deployed
Investigator (over A2A, with a Google ID token) to diagnose it.

  python -m deploy.cloud_check [--fault bad_env_var --service orders] [--keep]

Needs: gcloud signed in with run.invoker on pp-investigator; .env with
INVESTIGATOR_TOKEN and FAULT_TOKEN. Resets the services afterwards unless --keep.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

PROJECT = os.environ.setdefault("GCP_PROJECT", "pagerpilot-csci599")
REGION = os.environ.setdefault("GCP_REGION", "us-central1")
os.environ.setdefault("VICTIM_IMAGE", f"{REGION}-docker.pkg.dev/{PROJECT}/pagerpilot/victim")
os.environ.setdefault("VICTIM_SA", f"victim-sa@{PROJECT}.iam.gserviceaccount.com")
os.environ["PAGERPILOT_PLATFORM"] = "gcp"

from investigator.a2a_client import investigate_remote  # noqa: E402
from investigator.llm import load_dotenv  # noqa: E402
from shared.schemas import Alert, InvestigateRequest, Service, Signal  # noqa: E402
from victim.faults import FAULTS  # noqa: E402
from victim.infra import get_platform  # noqa: E402
from victim.monitor import Traffic  # noqa: E402


def gcloud(*args: str) -> str:
    return subprocess.run(["gcloud", *args, "--project", PROJECT], check=True, text=True,
                          capture_output=True).stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m deploy.cloud_check")
    ap.add_argument("--fault", default="bad_env_var")
    ap.add_argument("--service", default="orders")
    ap.add_argument("--traffic-s", type=float, default=45)
    ap.add_argument("--keep", action="store_true", help="leave the fault in place")
    args = ap.parse_args(argv)
    load_dotenv()

    p = get_platform()
    url = gcloud("run", "services", "describe", "pp-investigator", "--region", REGION,
                 "--format", "value(status.url)")
    front = p.url("frontend")
    print(f"investigator {url}\nfrontend     {front}", flush=True)

    t0 = datetime.now(timezone.utc)
    rec = FAULTS[args.fault](p, args.service)
    print(f"injected {args.fault} on {args.service}: {rec.revision_before} -> {rec.revision_after}",
          flush=True)

    traffic = Traffic(front, rps=2, workers=4)
    traffic.start()
    time.sleep(args.traffic_s)
    traffic.stop()
    print(f"traffic: {traffic.stats()}", flush=True)
    time.sleep(10)  # let Cloud Logging catch up

    req = InvestigateRequest(
        incident_id=f"cloud-check-{t0:%H%M%S}",
        alert=Alert(service=Service.frontend, signal=Signal.error_rate, value=1.0, threshold=0.05,
                    started_at=t0 - timedelta(seconds=5), summary="frontend errors over threshold"),
        max_rounds=3)
    id_token = gcloud("auth", "print-identity-token")
    t = time.monotonic()
    resp, task = investigate_remote(url, req, os.environ["INVESTIGATOR_TOKEN"],
                                    extra_headers={"X-Serverless-Authorization": f"Bearer {id_token}"})
    a = resp.suggested_action
    ok_cause = (resp.root_cause.value == rec.expected_root_cause
                and resp.root_cause_service.value == rec.expected_root_cause_service)
    ok_action = bool(a) and a.action.value in rec.accepted_actions
    print(f"\ndiagnosis in {time.monotonic() - t:.1f}s, {resp.retrieval_rounds} round(s): "
          f"{resp.root_cause.value}@{resp.root_cause_service.value} conf={resp.confidence}")
    print(f"action: {a.model_dump(mode='json') if a else None}")
    print(f"evidence: {[e.id for e in resp.evidence]}")
    print(f"guards: {task.get('metadata', {}).get('guards')}")
    print(f"expected {rec.expected_root_cause}@{rec.expected_root_cause_service} "
          f"{rec.accepted_actions} -> cause {'OK' if ok_cause else 'WRONG'}, "
          f"action {'OK' if ok_action else 'WRONG'}")

    if not args.keep:
        p.reset_all()
        print("services reset to healthy")
    return 0 if ok_cause and ok_action else 1


if __name__ == "__main__":
    sys.exit(main())
