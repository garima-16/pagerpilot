"""Search index over the runbook and postmortem corpus.

Documents are chunked by `## ` heading, so a citation can point at one section
(e.g. rb-03-memory-leak#fix). Search is hybrid:
  - embeddings (NIM) for meaning: "instance killed" finds "memory limit exceeded"
  - keyword scoring for exact log text: "pricing_v2", "db-replica-old.internal"
The corpus is ~70 chunks, so the index is a JSON file with vectors and a
numpy-free cosine; no vector database is needed at this size. It is built once
and baked into the Investigator image.

  python -m investigator.build_index          # build investigator/index/index.json
  python -m investigator.build_index --search "memory limit exceeded"
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CORPUS_DIR = HERE / "corpus"
INDEX_FILE = HERE / "index" / "index.json"

_WORD = re.compile(r"[a-z0-9_][a-z0-9_.\-']*[a-z0-9_]|[a-z0-9_]")


def tokens(text: str) -> list[str]:
    return [t for t in _WORD.findall(text.lower()) if len(t) > 2]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


@dataclass
class Chunk:
    id: str           # "<doc_id>#<section-slug>", what the Investigator cites
    doc_id: str
    type: str         # runbook | postmortem
    status: str       # current | deprecated
    title: str
    section: str
    text: str
    services: list[str]
    faults: list[str]
    embedding: list[float] | None = None


def parse_doc(path: Path) -> list[Chunk]:
    raw = path.read_text()
    _, front, body = raw.split("---", 2)
    meta = yaml.safe_load(front)
    title = next((l[2:].strip() for l in body.splitlines() if l.startswith("# ")), meta["id"])
    chunks = []
    for part in re.split(r"^## ", body, flags=re.M)[1:]:
        heading, _, text = part.partition("\n")
        heading = heading.strip()
        status = meta.get("status", "current")
        banner = "[DEPRECATED DOCUMENT] " if status == "deprecated" else ""
        chunks.append(Chunk(
            id=f"{meta['id']}#{_slug(heading)}", doc_id=meta["id"], type=meta["type"],
            status=status, title=title, section=heading,
            text=f"{banner}{title} / {heading}\n{text.strip()}",
            services=list(meta.get("services", [])), faults=list(meta.get("faults", []))))
    return chunks


def load_corpus() -> list[Chunk]:
    return [c for p in sorted(CORPUS_DIR.glob("*.md")) for c in parse_doc(p)]


class Index:
    def __init__(self, chunks: list[Chunk], embed_model: str | None):
        self.chunks = chunks
        self.embed_model = embed_model
        self._tok = [Counter(tokens(c.text)) for c in chunks]
        df = Counter(t for tc in self._tok for t in tc)
        n = len(chunks)
        self._idf = {t: math.log(1 + n / d) for t, d in df.items()}
        self.by_id = {c.id: c for c in chunks}

    # ---- persistence ------------------------------------------------------
    def save(self) -> None:
        INDEX_FILE.parent.mkdir(exist_ok=True)
        INDEX_FILE.write_text(json.dumps({"embed_model": self.embed_model,
                                          "chunks": [c.__dict__ for c in self.chunks]}))

    @classmethod
    def load(cls) -> "Index":
        data = json.loads(INDEX_FILE.read_text())
        chunks = [Chunk(**c) for c in data["chunks"]]
        # Held-out evaluation: hide every runbook and postmortem tagged with these faults,
        # e.g. PAGERPILOT_HOLDOUT_FAULTS=bad_env_var,memory_leak. Unset in normal use.
        held = {f.strip() for f in os.environ.get("PAGERPILOT_HOLDOUT_FAULTS", "").split(",") if f.strip()}
        if held:
            chunks = [c for c in chunks if not held & set(c.faults)]
        return cls(chunks, data["embed_model"])

    # ---- search -----------------------------------------------------------
    def _keyword(self, q: list[str], i: int) -> float:
        tc = self._tok[i]
        return sum(self._idf.get(t, 0.0) for t in set(q) if t in tc)

    def search(self, query: str, k: int = 4, query_vec: list[float] | None = None,
               exclude: set[str] = frozenset(), alpha: float = 0.6) -> list[tuple[Chunk, float]]:
        """Hybrid score = alpha * cosine + (1 - alpha) * normalised keyword score."""
        q = tokens(query)
        kw = [self._keyword(q, i) for i in range(len(self.chunks))]
        top_kw = max(kw) or 1.0
        scored = []
        for i, c in enumerate(self.chunks):
            if c.id in exclude:
                continue
            cos = _cosine(query_vec, c.embedding) if query_vec and c.embedding else 0.0
            w = alpha if query_vec else 0.0
            scored.append((c, w * cos + (1 - w) * kw[i] / top_kw))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:k]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def build(with_embeddings: bool = True) -> Index:
    chunks = load_corpus()
    model = None
    if with_embeddings:
        from investigator.llm import NimClient
        client = NimClient()
        for c, vec in zip(chunks, client.embed([c.text for c in chunks], "passage")):
            c.embedding = vec
        model = client.embed_model
    idx = Index(chunks, model)
    idx.save()
    return idx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m investigator.build_index")
    ap.add_argument("--no-embeddings", action="store_true", help="keyword-only index")
    ap.add_argument("--search")
    args = ap.parse_args(argv)
    if args.search:
        idx = Index.load()
        vec = None
        if idx.embed_model:
            from investigator.llm import NimClient
            vec = NimClient().embed([args.search], "query")[0]
        for c, s in idx.search(args.search, k=5, query_vec=vec):
            print(f"{s:.3f}  {c.id}  ({c.status})")
        return 0
    idx = build(not args.no_embeddings)
    docs = len({c.doc_id for c in idx.chunks})
    print(f"indexed {len(idx.chunks)} chunks from {docs} documents "
          f"(embeddings: {idx.embed_model or 'none'}) -> {INDEX_FILE.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
