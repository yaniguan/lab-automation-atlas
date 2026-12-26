"""Regression tests for #46: committed results/ and doc counts track atlas.json."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

import scripts.check_licenses as check_licenses_mod
import scripts.check_results_drift as drift_mod
import scripts.export_croissant as export_mod
from lab_atlas.catalog import load_catalog

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def repo_copy(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "results", tmp_path / "results")
    shutil.copytree(ROOT / "docs", tmp_path / "docs")
    shutil.copy(ROOT / "README.md", tmp_path / "README.md")
    shutil.copy(ROOT / "atlas.json", tmp_path / "atlas.json")
    return tmp_path


def _catalog() -> dict:
    return json.loads((ROOT / "atlas.json").read_text(encoding="utf-8"))


def test_committed_artifacts_match_catalog():
    assert drift_mod.check_drift(_catalog(), ROOT) == []
    assert drift_mod.main([]) == 0


def test_committed_results_record_provenance():
    catalog = _catalog()
    n_datasets = sum(1 for e in catalog["entries"] if e["category"] == "dataset")
    croissant = json.loads((ROOT / "results" / "croissant_export.json").read_text(encoding="utf-8"))
    assert croissant["summary"]["dataset_entries"] == n_datasets
    assert croissant["summary"]["provenance"]["catalog_entries"] == len(catalog["entries"])
    assert croissant["summary"]["provenance"]["git_commit"]
    audit = croissant["summary"]["upstream_license_audit"]
    assert audit["status_counts"].get("mismatch", 0) == 0
    r17 = json.loads((ROOT / "results" / "r17_atlas_guard_squeeze.json").read_text(encoding="utf-8"))
    assert r17["environment"]["catalog_entries"] == len(catalog["entries"])
    assert r17["environment"]["git_commit"]


def test_dummy_dataset_entry_fails_drift_check(repo_copy: Path):
    catalog = _catalog()
    dummy = copy.deepcopy(next(e for e in catalog["entries"] if e["id"] == "wlp"))
    dummy["id"] = "dummy-dataset"
    dummy["name"] = "Dummy Dataset"
    catalog["entries"].append(dummy)
    (repo_copy / "atlas.json").write_text(json.dumps(catalog), encoding="utf-8")

    errors = drift_mod.check_drift(catalog, repo_copy)
    joined = "\n".join(errors)
    assert "croissant_export.json: dataset_entries=38" in joined
    assert "missing dataset entries ['dummy-dataset']" in joined
    assert "r17_atlas_guard_squeeze.json: catalog_entries=94" in joined
    assert "category table says dataset=38" in joined
    assert "README.md: says Export the 38 dataset entries" in joined
    assert drift_mod.main(["--root", str(repo_copy)]) == 1


def test_stale_docs_total_fails_drift_check(repo_copy: Path):
    docs = repo_copy / "docs" / "ARCHITECTURE_AND_HISTORY.md"
    docs.write_text(docs.read_text(encoding="utf-8").replace("All `94` entries", "All `84` entries"), encoding="utf-8")
    errors = drift_mod.check_drift(_catalog(), repo_copy)
    assert any("All `84` entries" in e for e in errors)


def test_stale_r17_and_croissant_fail_drift_check(repo_copy: Path):
    r17_path = repo_copy / "results" / "r17_atlas_guard_squeeze.json"
    r17 = json.loads(r17_path.read_text(encoding="utf-8"))
    r17["environment"]["catalog_entries"] = 84
    r17_path.write_text(json.dumps(r17), encoding="utf-8")
    cr_path = repo_copy / "results" / "croissant_export.json"
    cr = json.loads(cr_path.read_text(encoding="utf-8"))
    cr["summary"]["structurally_valid"] = 29
    cr["entries"] = cr["entries"][:29]
    cr_path.write_text(json.dumps(cr), encoding="utf-8")
    errors = "\n".join(drift_mod.check_drift(_catalog(), repo_copy))
    assert "catalog_entries=84" in errors
    assert "structurally_valid=29" in errors
    assert "chemotion-files-eln" in errors


def test_fetch_upstream_audits_non_hf_entries(monkeypatch, tmp_path: Path):
    calls: list[tuple[str, bool]] = []

    def fake_fetch(url, headers=None, timeout=15.0, max_attempts=3, resolve_dns=True):
        calls.append((url, resolve_dns))
        if "zenodo.org/api/records/" in url:
            return {"metadata": {"license": {"id": "cc-by-4.0"}}}
        return {}

    monkeypatch.setattr(export_mod, "default_json_fetcher", fake_fetch)
    monkeypatch.setattr(export_mod, "fetch_upstream", lambda hf_id: (None, "offline"))
    monkeypatch.setattr(export_mod, "mlcroissant_validate", lambda rec: None)
    out = tmp_path / "croissant.json"
    assert export_mod.main(["--json-out", str(out), "--fetch-upstream", "--no-resolve-dns"]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in report["entries"]}
    zenodo = [a for a in by_id["chemotion-files-eln"]["upstream_license_audit"] if a["source"] == "zenodo"]
    assert zenodo and zenodo[0]["status"] == "match"
    assert by_id["scatterlab-sdl-campaign"]["upstream_license_audit"][0]["source"] == "github"
    summary = report["summary"]
    assert summary["upstream_license_audit"]["resolve_dns"] is False
    assert "indpensim-fermentation-logs" in summary["upstream_license_audit"]["entries_without_upstream_api"]
    assert summary["provenance"]["catalog_entries"] == len(load_catalog()["entries"])
    assert calls and all(resolve is False for _, resolve in calls)


def test_default_fetcher_resolves_dns_unless_disabled(monkeypatch):
    seen: list[bool] = []

    def fake_validate(url, require_https=True, resolve_dns=True):
        seen.append(resolve_dns)
        raise ValueError("stop before network")

    monkeypatch.setattr(check_licenses_mod, "validate_url_target", fake_validate)
    for flag in (True, False):
        with pytest.raises(ValueError):
            check_licenses_mod.default_json_fetcher("https://zenodo.org/api/records/1", resolve_dns=flag)
    assert seen == [True, False]
