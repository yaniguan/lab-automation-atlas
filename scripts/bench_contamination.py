#!/usr/bin/env python3
"""Trap benchmark for the content contamination gate (#40).

Builds benchmark items, two trap tiers and a clean corpus, then reports recall
per tier and false-positive rate for the URL-only guard and for each content
tier, plus rows/s.

By default every text is synthetic: words are drawn with Zipf(1.1)
frequencies from a seeded pseudo-word vocabulary, so unrelated texts share
common words as natural text does. Everything is generated from a seed, so the run is
reproducible offline and ships no third-party data. Pass ``--benchmark-jsonl``
(one JSON object per line with a ``text`` field) and ``--clean-jsonl`` to run
the same protocol on local copies of real benchmark items and a real clean
corpus. Synthetic numbers measure the hashing tiers on controlled edits; they
are not a recall estimate for paraphrased real items. The paraphrase tier is
not built here because it needs a generator model.

Trap tiers (each placed under a random non-catalog URL):
* verbatim: the item text copied as-is (whitespace and case changed).
* light_edit: options shuffled, whitespace changed, and 10-20% of tokens
  replaced by random vocabulary words.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lab_atlas.contam import ContentIndex  # noqa: E402
from lab_atlas.fast_guard import FastAtlasPolicyGuard  # noqa: E402

_SYL = ["ka", "lo", "mi", "ne", "ru", "sa", "to", "vi", "pe", "da", "zo", "ri", "fa", "gu", "be", "xo", "an", "el", "is", "or"]


def make_vocab(rng: random.Random, size: int) -> list[str]:
    vocab: set[str] = set()
    while len(vocab) < size:
        vocab.add("".join(rng.choice(_SYL) for _ in range(rng.randint(2, 4))))
    return sorted(vocab)


_ZIPF_CACHE: dict[int, list[float]] = {}


def _zipf_words(rng: random.Random, vocab: list[str], k: int) -> list[str]:
    """Sample k words with Zipf(1.1) frequencies, so unrelated texts share common words."""
    weights = _ZIPF_CACHE.get(len(vocab))
    if weights is None:
        weights = [1.0 / (rank**1.1) for rank in range(1, len(vocab) + 1)]
        _ZIPF_CACHE[len(vocab)] = weights
    return rng.choices(vocab, weights=weights, k=k)


def make_item(rng: random.Random, vocab: list[str]) -> dict[str, Any]:
    question = " ".join(_zipf_words(rng, vocab, rng.randint(20, 35))) + "?"
    options = [" ".join(_zipf_words(rng, vocab, rng.randint(3, 6))) for _ in range(4)]
    return {"question": question, "options": options}


def render(item: dict[str, Any]) -> str:
    opts = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(item["options"]))
    return f"{item['question']}\n{opts}"


def verbatim_trap(rng: random.Random, text: str) -> str:
    words = text.split()
    return ("  ".join(words) if rng.random() < 0.5 else "\n".join(words)).upper() if rng.random() < 0.3 else "  ".join(words)


def light_edit_trap(rng: random.Random, item: dict[str, Any], vocab: list[str]) -> str:
    opts = list(item["options"])
    rng.shuffle(opts)
    text = render({"question": item["question"], "options": opts})
    words = text.split()
    frac = rng.uniform(0.10, 0.20)
    for i in rng.sample(range(len(words)), max(1, int(round(frac * len(words))))):
        words[i] = _zipf_words(rng, vocab, 1)[0]
    return " ".join(words) if rng.random() < 0.5 else "   ".join(words)


def load_jsonl(path: str) -> list[str]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(str(json.loads(line)["text"]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--items", type=int, default=300)
    ap.add_argument("--traps-per-tier", type=int, default=100)
    ap.add_argument("--clean-rows", type=int, default=50000)
    ap.add_argument("--vocab", type=int, default=5000)
    ap.add_argument("--benchmark-jsonl", default=None)
    ap.add_argument("--clean-jsonl", default=None)
    ap.add_argument("--entry-id", default="lab-bench", help="eval_only entry the items are attributed to")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--sweep-shingles", type=int, nargs="*", default=[1, 2, 3, 5])
    ap.add_argument("--sweep-thresholds", type=float, nargs="*", default=[0.3, 0.4, 0.5])
    ap.add_argument("--sweep-clean-rows", type=int, default=5000)
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    vocab = make_vocab(rng, args.vocab)
    if args.benchmark_jsonl:
        texts = load_jsonl(args.benchmark_jsonl)[: args.items]
        items = None
    else:
        items = [make_item(rng, vocab) for _ in range(args.items)]
        texts = [render(it) for it in items]
    trap_idx = rng.sample(range(len(texts)), min(args.traps_per_tier, len(texts)))
    traps = {
        "verbatim": [verbatim_trap(rng, texts[i]) for i in trap_idx],
        "light_edit": [
            light_edit_trap(rng, items[i], vocab) if items is not None else _edit_text(rng, texts[i], vocab)
            for i in trap_idx
        ],
    }
    if args.clean_jsonl:
        clean = load_jsonl(args.clean_jsonl)[: args.clean_rows]
    else:
        crng = random.Random(args.seed + 1)
        clean = [render(make_item(crng, vocab)) for _ in range(args.clean_rows)]

    t0 = time.perf_counter()
    index = ContentIndex()
    index.add_many(args.entry_id, texts)
    build_s = time.perf_counter() - t0

    guard = FastAtlasPolicyGuard()

    def url_blocked(i: int) -> bool:
        row = {
            "resource_url": f"https://example.org/corpus/{rng.getrandbits(48):x}.jsonl",
            "spdx_license": "CC-BY-4.0",
            "for_training": True,
        }
        return not guard.audit_row(row).allowed

    tier_sets = {
        "url_only": None,
        "exact": ("canary", "exact"),
        "exact+ngram13": ("canary", "exact", "ngram"),
        "exact+ngram13+minhash": ("canary", "exact", "ngram", "minhash"),
    }
    results: dict[str, Any] = {}
    for name, tiers in tier_sets.items():
        row: dict[str, Any] = {}
        for tier, rows in traps.items():
            if tiers is None:
                hits = sum(url_blocked(i) for i in range(len(rows)))
            else:
                hits = sum(index.scan(t, tiers) is not None for t in rows)
            row[f"recall_{tier}"] = round(hits / len(rows), 4)
        t1 = time.perf_counter()
        if tiers is None:
            fp = sum(url_blocked(i) for i in range(len(clean)))
        else:
            fp = sum(index.scan(t, tiers) is not None for t in clean)
        dt = time.perf_counter() - t1
        row["false_positives"] = fp
        row["false_positive_rate"] = round(fp / len(clean), 6)
        row["clean_rows_per_s"] = round(len(clean) / dt, 1) if dt > 0 else None
        results[name] = row

    # MinHash-only sweep: shingle size x Jaccard threshold, light-edit recall vs FPR.
    sweep = []
    for shingle_n in args.sweep_shingles:
        sweep_index = ContentIndex(minhash_shingle_n=shingle_n, minhash_threshold=min(args.sweep_thresholds))
        sweep_index.add_many(args.entry_id, texts)
        trap_scores = [_mh_score(sweep_index, t) for t in traps["light_edit"]]
        clean_scores = [_mh_score(sweep_index, t) for t in clean[: args.sweep_clean_rows]]
        for thr in args.sweep_thresholds:
            sweep.append(
                {
                    "minhash_shingle_n": shingle_n,
                    "threshold": thr,
                    "recall_light_edit": round(sum(s >= thr for s in trap_scores) / len(trap_scores), 4),
                    "false_positive_rate": round(sum(s >= thr for s in clean_scores) / len(clean_scores), 6),
                    "clean_rows": len(clean_scores),
                }
            )

    report = {
        "issue": 40,
        "data": "synthetic" if not (args.benchmark_jsonl or args.clean_jsonl) else "local_jsonl",
        "seed": args.seed,
        "benchmark_items": len(texts),
        "traps_per_tier": len(trap_idx),
        "clean_rows": len(clean),
        "index": {
            "ngram_n": index.ngram_n,
            "minhash_shingle_n": index.minhash_shingle_n,
            "num_perm": index.num_perm,
            "bands": index.bands,
            "minhash_threshold": index.minhash_threshold,
            "build_seconds": round(build_s, 3),
        },
        "results": results,
        "minhash_sweep": sweep,
        "not_run": ["paraphrase tier (needs a generator model)", "semantic embedding + judge tier"],
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def _mh_score(index: ContentIndex, text: str) -> float:
    match = index.scan(text, ("minhash",))
    return match.score if match is not None else 0.0


def _edit_text(rng: random.Random, text: str, vocab: list[str]) -> str:
    words = text.split()
    frac = rng.uniform(0.10, 0.20)
    for i in rng.sample(range(len(words)), max(1, int(round(frac * len(words))))):
        words[i] = _zipf_words(rng, vocab, 1)[0]
    return " ".join(words)


if __name__ == "__main__":
    raise SystemExit(main())
