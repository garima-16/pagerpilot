"""Commander -> Investigator over A2A, using investigator/a2a_client.investigate_remote.

Local:     INVESTIGATOR_URL=http://127.0.0.1:8090/  INVESTIGATOR_TOKEN=...
Cloud Run: the Investigator is deployed --no-allow-unauthenticated; set
           INVESTIGATOR_CLOUD_RUN_AUTH=true and the Commander's service account
           (which holds run.invoker on it) mints a Google ID token, sent in
           X-Serverless-Authorization. The shared bearer token stays in Authorization.
"""
from __future__ import annotations

import time
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from investigator.a2a_client import A2AError, investigate_remote
from shared.schemas import InvestigateRequest, InvestigateResponse

from .config import settings

_id_token: tuple[str, float] | None = None


def _cloud_run_header() -> dict[str, str]:
    global _id_token
    if not settings.investigator_cloud_run_auth:
        return {}
    if _id_token is None or time.time() > _id_token[1] - 300:
        import google.auth.transport.requests
        import google.oauth2.id_token

        u = urlparse(settings.investigator_url)
        audience = f"{u.scheme}://{u.netloc}"
        tok = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)
        _id_token = (tok, time.time() + 3600)
    return {"X-Serverless-Authorization": f"Bearer {_id_token[0]}"}


def investigate(req: InvestigateRequest) -> tuple[InvestigateResponse, dict]:
    """Return (response, task). Raises A2AError on auth, protocol, schema or task failure.

    A reply that breaks the contract (wrong enum, missing or extra fields) surfaces from
    investigate_remote as a pydantic ValidationError; it is turned into A2AError so the
    graph escalates instead of crashing (found by attack A4, schema variant).
    """
    try:
        return investigate_remote(settings.investigator_url, req, settings.investigator_token,
                                  extra_headers=_cloud_run_header())
    except A2AError:
        raise
    except ValidationError as e:
        raise A2AError(f"reply failed the contract: {e.error_count()} schema errors") from e
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        raise A2AError(f"{type(e).__name__}: {str(e)[:200]}") from e


__all__ = ["A2AError", "investigate"]
