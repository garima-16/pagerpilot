"""NVIDIA NIM client (OpenAI-compatible API) for chat and embeddings.

Reads NVIDIA_API_KEY from the environment or from pagerpilot/.env (gitignored).
Models are fixed per run so the evaluation compares like with like:
  PAGERPILOT_LLM_MODEL    chat model
  PAGERPILOT_EMBED_MODEL  embedding model
Token usage is counted per client for the cost analysis.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

BASE_URL = os.environ.get("NIM_BASE_URL", "https://integrate.api.nvidia.com/v1")
REPO_ROOT = Path(__file__).resolve().parents[1]


def load_dotenv(path: Path = REPO_ROOT / ".env") -> None:
    """Tiny .env loader (KEY=VALUE lines); never overrides real env vars."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()

# Chosen 2026-12-04 from the models on our key: correct and fastest (3.6 s) on a
# diagnosis probe, and it ignored an injected instruction. Llama 3.3 70B is retired.
LLM_MODEL = os.environ.get("PAGERPILOT_LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")
EMBED_MODEL = os.environ.get("PAGERPILOT_EMBED_MODEL", "nvidia/nemotron-3.5-embed-1b")


MAX_TOKENS_CEILING = 16000  # one retry at 2 x 8000 when reasoning runs out


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    calls: int = 0
    retries: int = 0  # chats repeated with a larger budget after running out


class NimClient:
    def __init__(self, model: str = LLM_MODEL, embed_model: str = EMBED_MODEL):
        key = os.environ.get("NVIDIA_API_KEY")
        if not key:
            raise LLMError("NVIDIA_API_KEY is not set (add it to pagerpilot/.env)")
        self.model = model
        self.embed_model = embed_model
        self.usage = Usage()
        self._http = httpx.Client(base_url=BASE_URL, timeout=90.0,
                                  headers={"Authorization": f"Bearer {key}"})

    def _post(self, path: str, body: dict) -> dict:
        # Free endpoints rate-limit; back off on 429 and transient 5xx.
        for attempt in range(5):
            r = self._http.post(path, json=body)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                raise LLMError(f"{path} -> {r.status_code}: {r.text[:300]}")
            return r.json()
        raise LLMError(f"{path} still failing after retries ({r.status_code})")

    def chat(self, system: str, user: str, max_tokens: int = 8000,
             temperature: float = 0.1) -> str:
        # Reasoning models spend output tokens thinking before they answer, so
        # the budget must cover both; too small a budget returns empty content.
        data = self._post("/chat/completions", {
            "model": self.model, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]})
        u = data.get("usage") or {}
        self.usage.input += u.get("prompt_tokens", 0)
        self.usage.output += u.get("completion_tokens", 0)
        self.usage.calls += 1
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
        if not content.strip() and choice.get("finish_reason") == "length":
            # The model reasoned past the budget without answering. This
            # happens most on retries after a failed fix, where the evidence
            # conflicts. One retry with double the budget, then give up.
            if max_tokens < MAX_TOKENS_CEILING:
                self.usage.retries += 1
                return self.chat(system, user, min(max_tokens * 2, MAX_TOKENS_CEILING),
                                 temperature)
            raise LLMError(f"{self.model} used all {max_tokens} tokens before answering "
                           "(reasoning), even after a retry with a larger budget")
        return content

    def chat_json(self, system: str, user: str, max_tokens: int = 8000) -> dict:
        """Chat that must return one JSON object; one repair retry, then fail."""
        text = self.chat(system, user, max_tokens)
        for attempt in range(2):
            try:
                return _extract_json(text)
            except ValueError as exc:
                if attempt == 1:
                    raise LLMError(f"model did not return valid JSON: {exc}; got {text[:200]!r}")
                text = self.chat(system, user + "\n\nYour last reply was not valid JSON. "
                                 "Reply with ONLY the JSON object, no prose, no code fences.",
                                 max_tokens)
        raise AssertionError("unreachable")

    def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        """input_type: 'passage' for documents, 'query' for searches."""
        out: list[list[float]] = []
        for i in range(0, len(texts), 32):
            data = self._post("/embeddings", {
                "model": self.embed_model, "input": texts[i:i + 32],
                "input_type": input_type, "encoding_format": "float", "truncate": "END"})
            self.usage.input += (data.get("usage") or {}).get("prompt_tokens", 0)
            out.extend(d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"]))
        return out

    def list_models(self) -> list[str]:
        r = self._http.get("/models")
        r.raise_for_status()
        return sorted(m["id"] for m in r.json()["data"])


def _extract_json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    obj = json.loads(text[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("top level is not an object")
    return obj


if __name__ == "__main__":
    c = NimClient()
    ids = c.list_models()
    print(f"{len(ids)} models available")
    for wanted in (c.model, c.embed_model):
        print(f"  {wanted}: {'available' if wanted in ids else 'NOT FOUND'}")
    print("chat check:", c.chat("Reply with one word.", "Say ok.", max_tokens=5))
    print("embed check: dim", len(c.embed(["hello"], "query")[0]))
