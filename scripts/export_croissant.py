#!/usr/bin/env python3
"""Export dataset entries as Croissant JSON-LD and measure validity (#41).

Steps:
1. Render every ``dataset`` entry with ``lab_atlas.croissant``.
2. Run the zero-dependency structural check on each record.
3. If ``mlcroissant`` is installed, run its validator on each record and
   count passes, errors and warnings by message type.
4. With ``--fetch-upstream``, fetch the Hugging Face Croissant record for every
   entry that has a ``huggingface_id`` and diff its license against atlas.json,
   then run the Hugging Face / GitHub / Zenodo / Dataverse license audit from
   ``scripts/check_licenses.py`` over every dataset entry so entries without a
   Hugging Face record are diffed too.

The summary records the git commit and catalog entry count the run was made
on; ``scripts/check_results_drift.py`` compares them against atlas.json in CI.

Usage::

    python scripts/export_croissant.py --out-dir reports/croissant \
        --json-out results/croissant_export.json [--fetch-upstream]
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from lab_atlas.catalog import load_catalog  # noqa: E402
from lab_atlas.croissant import (  # noqa: E402
    compare_license,
    export_croissant,
    structural_errors,
    upstream_license_ids,
)

from check_licenses import check_catalog_licenses, default_json_fetcher  # noqa: E402

HF_CROISSANT_URL = "https://huggingface.co/api/datasets/{hf_id}/croissant"


def _issue_kind(message: str) -> str:
    """Collapse a validator message into a stable type key."""
    msg = re.sub(r"^\s*-\s*", "", message.strip())
    msg = re.sub(r"\[Metadata\(.*\)\]\s*", "", msg)
    return msg[:160]


def mlcroissant_validate(record: dict[str, Any]) -> dict[str, Any] | None:
    try:
        import mlcroissant as mlc  # type: ignore
    except ImportError:
        return None

    class _Capture(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.lines: list[str] = []

        def emit(self, rec: logging.LogRecord) -> None:
            self.lines.extend(rec.getMessage().splitlines())

    cap = _Capture()
    absl_logger = logging.getLogger("absl")
    absl_logger.addHandler(cap)
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(record, fh)
            path = fh.name
        try:
            mlc.Dataset(jsonld=path)
            ok, errors = True, []
        except Exception as exc:  # mlcroissant raises ValidationError
            ok = False
            errors = [ln for ln in str(exc).splitlines() if ln.strip().startswith("-")] or [str(exc)]
    finally:
        absl_logger.removeHandler(cap)
    warnings = [ln for ln in cap.lines if ln.strip().startswith("-")]
    return {"valid": ok, "errors": errors, "warnings": warnings}


def fetch_upstream(hf_id: str, timeout: float = 20.0) -> tuple[dict[str, Any] | None, str]:
    url = HF_CROISSANT_URL.format(hf_id=hf_id)
    req = urllib.request.Request(url, headers={"User-Agent": "lab-automation-atlas"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https host)
            return json.loads(resp.read().decode("utf-8")), "ok"
    except Exception as exc:  # network, 4xx or non-JSON
        return None, f"{type(exc).__name__}: {exc}"[:200]


def git_commit(root: Path = ROOT) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog", default=None)
    ap.add_argument("--out-dir", default=None, help="write one <id>.croissant.json per entry")
    ap.add_argument("--json-out", default=None, help="write the summary report here")
    ap.add_argument("--fetch-upstream", action="store_true", help="diff licenses against HF Croissant")
    ap.add_argument(
        "--no-resolve-dns",
        action="store_true",
        help="skip the resolved-IP SSRF check in the upstream license audit (for egress proxies that "
        "map public hosts to private ranges); literal URL checks still apply",
    )
    args = ap.parse_args(argv)

    catalog = load_catalog(args.catalog)
    records = export_croissant(catalog)
    entries = {e["id"]: e for e in catalog["entries"]}
    per_entry: list[dict[str, Any]] = []
    err_kinds: collections.Counter[str] = collections.Counter()
    warn_kinds: collections.Counter[str] = collections.Counter()
    ml_available = True
    for rec in records:
        eid = rec["atlas:id"]
        row: dict[str, Any] = {"id": eid, "structural_errors": structural_errors(rec)}
        res = mlcroissant_validate(rec)
        if res is None:
            ml_available = False
        else:
            row["mlcroissant_valid"] = res["valid"]
            row["mlcroissant_errors"] = res["errors"]
            row["mlcroissant_warnings"] = res["warnings"]
            err_kinds.update(_issue_kind(e) for e in res["errors"])
            warn_kinds.update(_issue_kind(w) for w in res["warnings"])
        if args.fetch_upstream and entries[eid].get("huggingface_id"):
            upstream, status = fetch_upstream(entries[eid]["huggingface_id"])
            row["upstream_status"] = status
            row["upstream_license"] = upstream_license_ids(upstream) if upstream else []
            row["license_diff"] = compare_license(entries[eid]["spdx_license"], upstream)
        per_entry.append(row)
        if args.out_dir:
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{eid}.croissant.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")

    if args.fetch_upstream:
        dataset_catalog = {**catalog, "entries": [e for e in catalog["entries"] if e["category"] == "dataset"]}
        resolve = not args.no_resolve_dns
        audit = check_catalog_licenses(
            dataset_catalog, fetcher=lambda u, h=None: default_json_fetcher(u, headers=h, resolve_dns=resolve)
        )
        by_entry: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for rec in audit["results"]:
            by_entry[rec["entry_id"]].append(
                {k: rec[k] for k in ("source", "target", "upstream_spdx", "status", "ok", "detail")}
            )
        for row in per_entry:
            row["upstream_license_audit"] = by_entry.get(row["id"], [])

    summary: dict[str, Any] = {
        "provenance": {
            "git_commit": git_commit(),
            "catalog_entries": len(catalog["entries"]),
        },
        "dataset_entries": len(records),
        "structurally_valid": sum(1 for r in per_entry if not r["structural_errors"]),
        "mlcroissant_available": ml_available,
    }
    if ml_available:
        import mlcroissant as mlc  # type: ignore

        summary["mlcroissant_version"] = getattr(mlc, "__version__", None) or _pkg_version("mlcroissant")
        summary["mlcroissant_valid"] = sum(1 for r in per_entry if r.get("mlcroissant_valid"))
        summary["mlcroissant_error_types"] = dict(err_kinds.most_common())
        summary["mlcroissant_warning_types"] = dict(warn_kinds.most_common())
    if args.fetch_upstream:
        diffs = collections.Counter(r["license_diff"] for r in per_entry if "license_diff" in r)
        summary["upstream_checked"] = sum(1 for r in per_entry if "license_diff" in r)
        summary["license_diff_counts"] = {k: diffs.get(k, 0) for k in ("agree", "disagree", "missing")}
        audited = [r for r in per_entry if r["upstream_license_audit"]]
        statuses = collections.Counter(a["status"] for r in audited for a in r["upstream_license_audit"])
        summary["upstream_license_audit"] = {
            "resolve_dns": not args.no_resolve_dns,
            "entries_with_upstream_api": len(audited),
            "entries_without_upstream_api": sorted(r["id"] for r in per_entry if not r["upstream_license_audit"]),
            "checks_by_source": dict(
                collections.Counter(a["source"] for r in audited for a in r["upstream_license_audit"])
            ),
            "status_counts": dict(sorted(statuses.items())),
            "not_ok": sorted(
                f"{r['id']}:{a['source']}:{a['status']}"
                for r in audited
                for a in r["upstream_license_audit"]
                if not a["ok"]
            ),
        }
    report = {"summary": summary, "entries": per_entry}
    text = json.dumps(report, indent=2) + "\n"
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["structurally_valid"] == len(records) else 1


def _pkg_version(name: str) -> str | None:
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
