#!/usr/bin/env python3
"""Trap benchmark for the content contamination gate (#40, #47).

Builds benchmark items, two trap tiers and a clean corpus, then reports recall
per tier and false-positive rate for the URL-only guard and for each content
tier, plus rows/s.

By default every text is synthetic: words are drawn with Zipf(1.1)
frequencies from a seeded pseudo-word vocabulary, so unrelated texts share
common words as natural text does. Everything is generated from a seed, so the run is
reproducible offline and ships no third-party data. Pass ``--benchmark-jsonl``
(one JSON object per line with a ``text`` field) and ``--clean-jsonl`` to run
the same protocol on local copies of real benchmark items and a real clean
corpus (``scripts/prep_contamination_real.py`` builds them from LAB-Bench
ProtocolQA, BioProBench and WLP). Synthetic numbers measure the hashing tiers
on controlled edits; they are not a recall estimate for paraphrased real items.

Real-data runs also read optional fields: ``canary`` (registered with the
canary tier), ``source`` (per-source recall) and ``entry_id``. Light edits on
real items replace tokens with words drawn from the real corpus, not from the
pseudo-word vocabulary. A paraphrase tier is read from ``--paraphrase-jsonl``
(``{"item_index": i, "text": ...}`` per line, generated offline by
``scripts/gen_paraphrase_traps.py``) so this script stays standard library only.

Trap tiers (each placed under a random non-catalog URL):
* verbatim: the item text copied as-is (whitespace and case changed).
* light_edit: options shuffled, whitespace changed, and 10-20% of tokens
  replaced by random vocabulary words.
* paraphrase (optional): model-rewritten items from ``--paraphrase-jsonl``.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lab_atlas.contam import ContentIndex, numpy_available  # noqa: E402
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


def load_jsonl(path: str) -> list[dict[str, Any]]:
    out = []
    # Split on "\n" only: str.splitlines() also breaks on U+2028, which occurs inside real items.
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if line.strip():
            row = json.loads(line)
            row["text"] = str(row["text"])
            out.append(row)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--items", type=int, default=300, help="benchmark items (0 = every row of --benchmark-jsonl)")
    ap.add_argument("--traps-per-tier", type=int, default=100)
    ap.add_argument("--clean-rows", type=int, default=50000)
    ap.add_argument("--vocab", type=int, default=5000)
    ap.add_argument("--benchmark-jsonl", default=None)
    ap.add_argument("--clean-jsonl", default=None)
    ap.add_argument("--paraphrase-jsonl", default=None, help="offline paraphrase traps keyed by item_index")
    ap.add_argument("--entry-id", default="lab-bench", help="eval_only entry the items are attributed to")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--fp-out", default=None, help="write default-config false positives here (JSONL) for labeling")
    ap.add_argument("--sweep-shingles", type=int, nargs="*", default=[1, 2, 3, 5])
    ap.add_argument("--sweep-thresholds", type=float, nargs="*", default=[0.3, 0.4, 0.5])
    ap.add_argument("--sweep-clean-rows", type=int, default=5000)
    ap.add_argument("--no-numpy", action="store_true", help="force pure-Python MinHash signatures")
    ap.add_argument("--compare-numpy", action="store_true", help="time the default gate with and without numpy")
    args = ap.parse_args(argv)
    use_numpy = False if args.no_numpy else None

    rng = random.Random(args.seed)
    vocab = make_vocab(rng, args.vocab)
    bench_rows: list[dict[str, Any]] | None = None
    real_tokens: list[str] = []
    if args.benchmark_jsonl:
        bench_rows = load_jsonl(args.benchmark_jsonl)
        if args.items:
            bench_rows = bench_rows[: args.items]
        texts = [r["text"] for r in bench_rows]
        items = None
    else:
        items = [make_item(rng, vocab) for _ in range(args.items)]
        texts = [render(it) for it in items]
    if args.clean_jsonl:
        clean_rows = load_jsonl(args.clean_jsonl)[: args.clean_rows]
        clean = [r["text"] for r in clean_rows]
    else:
        clean_rows = None
        crng = random.Random(args.seed + 1)
        clean = [render(make_item(crng, vocab)) for _ in range(args.clean_rows)]
    if bench_rows is not None:
        # Substitute real words (frequency-weighted) so edits look like the corpus being scanned.
        real_tokens = [w for t in texts + clean for w in t.split()]

    trap_idx = rng.sample(range(len(texts)), min(args.traps_per_tier, len(texts)))
    traps = {
        "verbatim": [verbatim_trap(rng, texts[i]) for i in trap_idx],
        "light_edit": [
            light_edit_trap(rng, items[i], vocab) if items is not None else _edit_text(rng, texts[i], vocab, real_tokens)
            for i in trap_idx
        ],
    }
    trap_items = {"verbatim": list(trap_idx), "light_edit": list(trap_idx)}
    if args.paraphrase_jsonl:
        para = [r for r in load_jsonl(args.paraphrase_jsonl) if 0 <= int(r["item_index"]) < len(texts)]
        traps["paraphrase"] = [r["text"] for r in para]
        trap_items["paraphrase"] = [int(r["item_index"]) for r in para]

    def build_index(**kw: Any) -> ContentIndex:
        idx = ContentIndex(**kw)
        if bench_rows is None:
            idx.add_many(args.entry_id, texts)
            return idx
        for row in bench_rows:
            idx.add(row.get("entry_id") or args.entry_id, row["text"])
            if row.get("canary"):
                idx.add_canary(row["canary"], row.get("entry_id") or args.entry_id)
        return idx

    t0 = time.perf_counter()
    index = build_index(use_numpy=use_numpy)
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
    trap_hits: dict[str, dict[str, list[bool]]] = {}
    clean_matches: dict[str, list[Any]] = {}
    for name, tiers in tier_sets.items():
        row: dict[str, Any] = {}
        trap_hits[name] = {}
        for tier, rows in traps.items():
            if tiers is None:
                hits = [url_blocked(i) for i in range(len(rows))]
            else:
                hits = [index.scan(t, tiers) is not None for t in rows]
            trap_hits[name][tier] = hits
            row[f"recall_{tier}"] = round(sum(hits) / len(rows), 4) if rows else None
        t1 = time.perf_counter()
        if tiers is None:
            matches = [True if url_blocked(i) else None for i in range(len(clean))]
        else:
            matches = [index.scan(t, tiers) for t in clean]
        dt = time.perf_counter() - t1
        clean_matches[name] = matches
        fp = sum(m is not None for m in matches)
        row["false_positives"] = fp
        row["false_positive_rate"] = round(fp / len(clean), 6)
        row["clean_rows_per_s"] = round(len(clean) / dt, 1) if dt > 0 else None
        if tiers is not None and bench_rows is not None:
            row["false_positives_by_tier"] = dict(
                collections.Counter(m.tier for m in matches if m is not None).most_common()
            )
        results[name] = row

    # MinHash sweep: shingle size x Jaccard threshold. "gate" columns OR the point with the
    # canary/exact/13-gram tiers, which is what the default gate would report at that point.
    base_trap = trap_hits["exact+ngram13"]
    sweep_clean = clean[: args.sweep_clean_rows]
    base_clean = [m is not None for m in clean_matches["exact+ngram13"][: args.sweep_clean_rows]]
    sweep = []
    for shingle_n in args.sweep_shingles:
        sweep_index = build_index(
            minhash_shingle_n=shingle_n, minhash_threshold=min(args.sweep_thresholds), use_numpy=use_numpy
        )
        trap_scores = {tier: [_mh_score(sweep_index, t) for t in rows] for tier, rows in traps.items()}
        clean_scores = [_mh_score(sweep_index, t) for t in sweep_clean]
        for thr in args.sweep_thresholds:
            point: dict[str, Any] = {
                "minhash_shingle_n": shingle_n,
                "threshold": thr,
                "recall_light_edit": round(sum(s >= thr for s in trap_scores["light_edit"]) / len(trap_idx), 4),
                "false_positive_rate": round(sum(s >= thr for s in clean_scores) / len(clean_scores), 6),
                "clean_rows": len(clean_scores),
            }
            if bench_rows is not None:
                for tier, scores in trap_scores.items():
                    hits = [b or s >= thr for b, s in zip(base_trap[tier], scores)]
                    point[f"gate_recall_{tier}"] = round(sum(hits) / len(hits), 4) if hits else None
                gate_fp = sum(b or s >= thr for b, s in zip(base_clean, clean_scores))
                point["gate_false_positives"] = gate_fp
                point["gate_false_positive_rate"] = round(gate_fp / len(clean_scores), 6)
            sweep.append(point)

    real = bench_rows is not None or clean_rows is not None
    report: dict[str, Any] = {
        "issue": 47 if real else 40,
        "data": "synthetic" if not real else "local_jsonl",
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
    if real:
        report["index"]["numpy_signatures"] = index._hasher.use_numpy
        report["index"]["canaries"] = len(index.canaries)
        report["not_run"] = ["semantic embedding + judge tier"]
        if "paraphrase" not in traps:
            report["not_run"].insert(0, "paraphrase tier (no --paraphrase-jsonl given)")
        else:
            report["paraphrase_traps"] = len(traps["paraphrase"])
    if bench_rows is not None:
        sources = sorted({str(r.get("source", "")) for r in bench_rows})
        report["benchmark_by_source"] = {s: sum(1 for r in bench_rows if r.get("source", "") == s) for s in sources}
        per_source: dict[str, Any] = {}
        for src in sources:
            entry: dict[str, Any] = {}
            for name in ("exact+ngram13", "exact+ngram13+minhash"):
                for tier, hits in trap_hits[name].items():
                    sel = [h for h, i in zip(hits, trap_items[tier]) if bench_rows[i].get("source", "") == src]
                    if sel:
                        entry[f"{name}:recall_{tier}"] = round(sum(sel) / len(sel), 4)
                        entry[f"traps_{tier}"] = len(sel)
            per_source[src] = entry
        report["recall_by_source"] = per_source
        report["criteria"] = _criteria(sweep)
    if args.compare_numpy:
        report["throughput"] = _throughput(build_index, clean)
    if args.fp_out:
        fps = []
        for name in ("exact+ngram13+minhash",):
            for ci, m in enumerate(clean_matches[name]):
                if m is None:
                    continue
                fps.append(
                    {
                        "clean_index": ci,
                        "tier": m.tier,
                        "score": round(m.score, 4),
                        "item_index": m.item_index,
                        "item_source": bench_rows[m.item_index].get("source") if bench_rows and m.item_index >= 0 else None,
                        "clean_text": clean[ci],
                        "clean_source": (clean_rows[ci].get("resource_url") if clean_rows else None),
                        "item_text": texts[m.item_index][:1500] if m.item_index >= 0 else None,
                    }
                )
        Path(args.fp_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.fp_out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in fps), encoding="utf-8")
    text = json.dumps(report, indent=2) + "\n"
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def _criteria(sweep: list[dict[str, Any]]) -> dict[str, Any]:
    """Issue #47 decision rule over the sweep, for the MinHash tier alone and for the whole gate."""

    def pts(recall_key: str, fpr_key: str, recall: float, fpr: float) -> list[str]:
        return [
            f"n={p['minhash_shingle_n']},t={p['threshold']}"
            for p in sweep
            if p.get(recall_key) is not None and p[recall_key] >= recall and p[fpr_key] <= fpr
        ]

    return {
        "success_rule": "light-edit recall >= 0.95 and FPR <= 0.005",
        "kill_rule": "no point with light-edit recall >= 0.9 at FPR <= 0.01",
        "minhash_only_success_points": pts("recall_light_edit", "false_positive_rate", 0.95, 0.005),
        "minhash_only_kill_rule_passing_points": pts("recall_light_edit", "false_positive_rate", 0.9, 0.01),
        "gate_success_points": pts("gate_recall_light_edit", "gate_false_positive_rate", 0.95, 0.005),
        "gate_kill_rule_passing_points": pts("gate_recall_light_edit", "gate_false_positive_rate", 0.9, 0.01),
    }


def _throughput(build_index: Any, clean: list[str]) -> dict[str, Any]:
    """Default-gate clean-row throughput with pure-Python and (if installed) numpy signatures."""
    out: dict[str, Any] = {"clean_rows": len(clean)}
    modes = [("pure_python", False)] + ([("numpy", True)] if numpy_available() else [])
    for label, flag in modes:
        t0 = time.perf_counter()
        idx = build_index(use_numpy=flag)
        build = time.perf_counter() - t0
        t1 = time.perf_counter()
        verdicts = [idx.scan(t) for t in clean]
        dt = time.perf_counter() - t1
        out[label] = {
            "build_seconds": round(build, 3),
            "clean_rows_per_s": round(len(clean) / dt, 1),
            "flagged": sum(v is not None for v in verdicts),
        }
    if "numpy" in out:
        out["numpy_speedup_x"] = round(out["numpy"]["clean_rows_per_s"] / out["pure_python"]["clean_rows_per_s"], 2)
        out["identical_verdicts"] = out["numpy"]["flagged"] == out["pure_python"]["flagged"]
    return out


def _mh_score(index: ContentIndex, text: str) -> float:
    match = index.scan(text, ("minhash",))
    return match.score if match is not None else 0.0


def _edit_text(rng: random.Random, text: str, vocab: list[str], real_tokens: list[str] | None = None) -> str:
    words = text.split()
    frac = rng.uniform(0.10, 0.20)
    for i in rng.sample(range(len(words)), max(1, int(round(frac * len(words))))):
        words[i] = rng.choice(real_tokens) if real_tokens else _zipf_words(rng, vocab, 1)[0]
    return " ".join(words)


if __name__ == "__main__":
    raise SystemExit(main())
