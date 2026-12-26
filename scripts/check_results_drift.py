#!/usr/bin/env python3
"""Fail when committed results/ files or doc counts disagree with atlas.json (#46).

Checks:
1. ``results/croissant_export.json``: ``dataset_entries`` and the exported entry
   ids match the ``dataset`` entries in atlas.json, and a fresh offline export
   (structural check only, no network) reproduces the committed ids and
   structural validity.
2. ``results/r17_atlas_guard_squeeze.json``: ``environment.catalog_entries``
   equals the number of catalog entries.
3. ``docs/ARCHITECTURE_AND_HISTORY.md``: the "All `N` entries" sentence and the
   per-category table counts match atlas.json.
4. ``README.md``: the "Export the N dataset entries" sentence matches.

Usage::

    python scripts/check_results_drift.py [--catalog atlas.json] [--root .]
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab_atlas.croissant import export_croissant, structural_errors  # noqa: E402

_DOCS_TOTAL_RE = re.compile(r"All `(\d+)` entries")
_DOCS_ROW_RE = re.compile(r"^\|\s*`([a-z_]+)`\s*\|[^|]*\|\s*(\d+)\s*\|", re.MULTILINE)
_README_EXPORT_RE = re.compile(r"Export the (\d+) dataset entries")


def check_drift(catalog: dict[str, Any], root: Path) -> list[str]:
    """Return one message per disagreement between committed artifacts and ``catalog``."""
    errors: list[str] = []
    entries = catalog["entries"]
    total = len(entries)
    by_cat = collections.Counter(e["category"] for e in entries)
    dataset_ids = [e["id"] for e in entries if e["category"] == "dataset"]

    croissant_path = root / "results" / "croissant_export.json"
    if not croissant_path.is_file():
        errors.append(f"{croissant_path.name}: missing")
    else:
        report = json.loads(croissant_path.read_text(encoding="utf-8"))
        summary = report.get("summary", {})
        if summary.get("dataset_entries") != len(dataset_ids):
            errors.append(
                f"croissant_export.json: dataset_entries={summary.get('dataset_entries')} "
                f"but atlas.json has {len(dataset_ids)} dataset entries"
            )
        committed_ids = [r.get("id") for r in report.get("entries", [])]
        missing = sorted(set(dataset_ids) - set(committed_ids))
        extra = sorted(set(committed_ids) - set(dataset_ids))
        if missing:
            errors.append(f"croissant_export.json: missing dataset entries {missing}")
        if extra:
            errors.append(f"croissant_export.json: entries not in atlas.json {extra}")
        prov_total = summary.get("provenance", {}).get("catalog_entries")
        if prov_total != total:
            errors.append(f"croissant_export.json: provenance.catalog_entries={prov_total} but atlas.json has {total}")
        fresh = export_croissant(catalog)
        fresh_valid = sum(1 for rec in fresh if not structural_errors(rec))
        if summary.get("structurally_valid") != fresh_valid:
            errors.append(
                f"croissant_export.json: structurally_valid={summary.get('structurally_valid')} "
                f"but a fresh offline export gives {fresh_valid}"
            )

    r17_path = root / "results" / "r17_atlas_guard_squeeze.json"
    if not r17_path.is_file():
        errors.append(f"{r17_path.name}: missing")
    else:
        env = json.loads(r17_path.read_text(encoding="utf-8")).get("environment", {})
        if env.get("catalog_entries") != total:
            errors.append(
                f"r17_atlas_guard_squeeze.json: catalog_entries={env.get('catalog_entries')} but atlas.json has {total}"
            )

    docs_path = root / "docs" / "ARCHITECTURE_AND_HISTORY.md"
    if docs_path.is_file():
        text = docs_path.read_text(encoding="utf-8")
        for m in _DOCS_TOTAL_RE.finditer(text):
            if int(m.group(1)) != total:
                errors.append(f"{docs_path.name}: says All `{m.group(1)}` entries but atlas.json has {total}")
        rows = {cat: int(n) for cat, n in _DOCS_ROW_RE.findall(text)}
        for cat in sorted(set(rows) | set(by_cat)):
            if rows.get(cat) != by_cat.get(cat):
                errors.append(
                    f"{docs_path.name}: category table says {cat}={rows.get(cat)} but atlas.json has {by_cat.get(cat, 0)}"
                )

    readme_path = root / "README.md"
    if readme_path.is_file():
        for m in _README_EXPORT_RE.finditer(readme_path.read_text(encoding="utf-8")):
            if int(m.group(1)) != len(dataset_ids):
                errors.append(
                    f"README.md: says Export the {m.group(1)} dataset entries but atlas.json has {len(dataset_ids)}"
                )
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog", default=None, help="catalog path (default: <root>/atlas.json)")
    ap.add_argument("--root", default=str(ROOT), help="repository root holding results/, docs/ and README.md")
    args = ap.parse_args(argv)

    root = Path(args.root)
    catalog_path = Path(args.catalog) if args.catalog else root / "atlas.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    errors = check_drift(catalog, root)
    for err in errors:
        print(f"DRIFT: {err}", file=sys.stderr)
    if errors:
        return 1
    print(f"OK: results/ and docs counts match {len(catalog['entries'])} catalog entries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
