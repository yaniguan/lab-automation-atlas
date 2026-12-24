#!/usr/bin/env python3
"""Build local JSONL inputs for the real-data contamination benchmark (#47).

Benchmark side (``eval_only`` entries in atlas.json):
* LAB-Bench ProtocolQA (108 items), fetched as JSON rows from the Hugging Face
  dataset viewer API. Each item is the question, its answer options and the
  protocol it asks about. The per-row canary GUID is kept in a ``canary``
  field and is not part of ``text``.
* BioProBench test split (PQA 1,200; ORD 1,161; ERR 1,200; GEN 772).

Clean side: the Wet Lab Protocols (WLP) corpus (MIT, ``train_commercial`` in
atlas.json; rows under its GitHub URL pass ``FastAtlasPolicyGuard``). Each
protocol's lines are merged greedily into rows of at least ``--min-words``
words. A clean row is dropped before the benchmark runs when its normalized
text is contained in a benchmark item, or a benchmark item of at least
``--min-words`` words is contained in it. That removes rows that literally
appear in a benchmark without using the hashing tiers under test.

Downloads go to ``--raw-dir`` (default ``data/contam/raw``) and are reused on
later runs; nothing is bundled with the repository. Standard library only.

Usage::

    python scripts/prep_contamination_real.py --out-dir data/contam
    python scripts/bench_contamination.py \\
        --benchmark-jsonl data/contam/benchmark.jsonl --clean-jsonl data/contam/clean.jsonl ...
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tarfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lab_atlas.contam import normalize  # noqa: E402
from lab_atlas.fast_guard import FastAtlasPolicyGuard  # noqa: E402

LAB_BENCH_ROWS = (
    "https://datasets-server.huggingface.co/rows?dataset=futurehouse/lab-bench"
    "&config=ProtocolQA&split=train&offset={offset}&length=100"
)
BIOPROBENCH_FILE = "https://huggingface.co/datasets/BioProBench/BioProBench/resolve/main/{name}_test.json"
BIOPROBENCH_TASKS = ("PQA", "ORD", "ERR", "GEN")
WLP_TARBALL = "https://codeload.github.com/chaitanya2334/WLP-Dataset/tar.gz/refs/heads/master"
WLP_URL = "https://github.com/chaitanya2334/WLP-Dataset"


def _get(url: str, timeout: float = 120.0, attempts: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "lab-automation-atlas"})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
                return resp.read()
        except Exception:
            if attempt == attempts:
                raise
            time.sleep(2.0 * attempt)
    raise AssertionError("unreachable")


def _cached(raw_dir: Path, name: str, url: str) -> bytes:
    path = raw_dir / name
    if not path.is_file():
        raw_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_get(url))
    return path.read_bytes()


def load_protocolqa(raw_dir: Path) -> list[dict[str, Any]]:
    path = raw_dir / "lab_bench_protocolqa.json"
    if not path.is_file():
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = json.loads(_get(LAB_BENCH_ROWS.format(offset=offset)))
            rows.extend(r["row"] for r in page["rows"])
            offset += len(page["rows"])
            if not page["rows"] or offset >= page.get("num_rows_total", 0):
                break
        raw_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def render_protocolqa(row: dict[str, Any]) -> str:
    options = [row["ideal"], *row.get("distractors", [])]
    opts = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(options))
    return f"{row['question']}\n{opts}\n{row.get('protocol') or ''}".strip()


def render_bioprobench(task: str, item: dict[str, Any]) -> str:
    if task == "PQA":
        opts = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(item["choices"]))
        return f"{item['question']}\n{opts}"
    if task == "ORD":
        return item["question"] + "\n" + "\n".join(item["wrong_steps"])
    if task == "ERR":
        ctx = item.get("context") or {}
        parts = [ctx.get("purpose"), ctx.get("prior_step"), item["corrupted_text"], ctx.get("next_step")]
        return "\n".join(p for p in parts if p)
    if task == "GEN":
        return item["input"] + "\n" + "\n".join(item["output"])
    raise ValueError(task)


def wlp_protocols(raw_dir: Path) -> list[tuple[str, list[str]]]:
    blob = _cached(raw_dir, "wlp.tar.gz", WLP_TARBALL)
    out = []
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in sorted(tar.getmembers(), key=lambda m: m.name):
            if member.isfile() and member.name.endswith(".txt") and "/protocol_" in member.name:
                fh = tar.extractfile(member)
                assert fh is not None
                lines = [ln.strip() for ln in fh.read().decode("utf-8", errors="replace").splitlines()]
                out.append((member.name.split("/", 1)[1], [ln for ln in lines if ln]))
    return out


def chunk_lines(lines: Iterable[str], min_words: int) -> list[str]:
    rows, buf, n = [], [], 0
    for ln in lines:
        buf.append(ln)
        n += len(ln.split())
        if n >= min_words:
            rows.append(" ".join(buf))
            buf, n = [], 0
    if buf:
        if rows and n < min_words:
            rows[-1] = rows[-1] + " " + " ".join(buf)
        else:
            rows.append(" ".join(buf))
    return rows


def drop_contained(clean: list[dict[str, Any]], bench_norm: list[str], min_words: int) -> tuple[list, int]:
    """Drop clean rows that literally appear in a benchmark item (or contain a whole item)."""
    blob = "\n".join(bench_norm)
    long_items = [b for b in bench_norm if len(b.split()) >= min_words]
    kept, dropped = [], 0
    for row in clean:
        norm = normalize(row["text"])
        if norm in blob or any(b in norm for b in long_items):
            dropped += 1
        else:
            kept.append(row)
    return kept, dropped


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out-dir", default=str(ROOT / "data" / "contam"))
    ap.add_argument("--raw-dir", default=None)
    ap.add_argument("--min-words", type=int, default=30)
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    raw_dir = Path(args.raw_dir) if args.raw_dir else out_dir / "raw"

    bench: list[dict[str, Any]] = []
    for row in load_protocolqa(raw_dir):
        bench.append({"text": render_protocolqa(row), "source": "lab-bench/ProtocolQA", "entry_id": "lab-bench",
                      "item_id": row["id"], "canary": row.get("canary")})
    for task in BIOPROBENCH_TASKS:
        items = json.loads(_cached(raw_dir, f"bioprobench_{task}_test.json", BIOPROBENCH_FILE.format(name=task)))
        for item in items:
            bench.append({"text": render_bioprobench(task, item), "source": f"bioprobench/{task}",
                          "entry_id": "bioprobench", "item_id": item["id"]})

    guard = FastAtlasPolicyGuard()
    clean: list[dict[str, Any]] = []
    for name, lines in wlp_protocols(raw_dir):
        url = f"{WLP_URL}/blob/master/{name}"
        verdict = guard.audit_row({"resource_url": url, "spdx_license": "MIT", "for_training": True})
        if not verdict.allowed:
            raise SystemExit(f"WLP row unexpectedly blocked by the URL guard: {url} ({verdict.policy_violation})")
        for i, text in enumerate(chunk_lines(lines, args.min_words)):
            clean.append({"text": text, "source": "wlp", "resource_url": url, "chunk": i})

    bench_norm = [normalize(b["text"]) for b in bench]
    clean_kept, dropped = drop_contained(clean, bench_norm, args.min_words)
    write_jsonl(out_dir / "benchmark.jsonl", bench)
    write_jsonl(out_dir / "clean.jsonl", clean_kept)
    summary = {
        "benchmark_items": len(bench),
        "benchmark_by_source": {s: sum(1 for b in bench if b["source"] == s) for s in sorted({b["source"] for b in bench})},
        "clean_rows_before_dedup": len(clean),
        "clean_rows_dropped_as_benchmark_text": dropped,
        "clean_rows": len(clean_kept),
        "clean_min_words": args.min_words,
        "wlp_protocols": len({r["resource_url"] for r in clean}),
    }
    (out_dir / "prep_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
