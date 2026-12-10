import json

import pytest

from lab_atlas.catalog import load_catalog
from lab_atlas.cli import main as cli_main
from lab_atlas.croissant import (
    CROISSANT_CONFORMS_TO,
    compare_license,
    entry_to_croissant,
    export_croissant,
    spdx_to_license_url,
    structural_errors,
    upstream_license_ids,
)


@pytest.fixture(scope="module")
def records():
    return export_croissant(load_catalog())


def test_every_dataset_entry_exports_structurally_valid(records):
    catalog = load_catalog()
    n_datasets = sum(1 for e in catalog["entries"] if e["category"] == "dataset")
    assert len(records) == n_datasets == 38
    for rec in records:
        assert structural_errors(rec) == [], rec["atlas:id"]
        assert rec["conformsTo"] == CROISSANT_CONFORMS_TO
        assert "distribution" not in rec


def test_eval_only_flag_and_warning_carried(records):
    by_id = {r["atlas:id"]: r for r in records}
    lab = by_id["lab-bench"]
    assert lab["atlas:evalOnly"] is True
    assert lab["atlas:allowedPurposes"] == ["eval_only"]
    assert "eval_only" in lab["atlas:contaminationWarning"]
    assert "Evaluation only" in lab["rai:dataLimitations"]
    assert lab["license"] == "https://spdx.org/licenses/CC-BY-SA-4.0.html"
    assert lab["url"] == "https://huggingface.co/datasets/futurehouse/lab-bench"
    assert lab["citeAs"] == "https://doi.org/10.48550/arXiv.2407.10362"
    assert by_id["protocols-io"]["atlas:evalOnly"] is False


def test_license_url_mapping():
    assert spdx_to_license_url("MIT") == "https://spdx.org/licenses/MIT.html"
    assert spdx_to_license_url("NOASSERTION", "https://x.org/terms") == "https://x.org/terms"
    assert spdx_to_license_url("LicenseRef-Per-Article", "https://y.org") == "https://y.org"
    assert spdx_to_license_url("Apache-2.0 AND MIT", "https://z.org") == "https://z.org"
    assert spdx_to_license_url("NOASSERTION", None) is None


def test_non_dataset_entry_rejected():
    with pytest.raises(ValueError):
        entry_to_croissant({"id": "x", "category": "software", "name": "x"})


def test_structural_errors_flag_fabricated_distribution_and_flag_mismatch(records):
    rec = dict(records[0])
    rec["distribution"] = [{"md5": "0" * 32}]
    rec["atlas:evalOnly"] = not rec["atlas:evalOnly"]
    errs = structural_errors(rec)
    assert any("distribution" in e for e in errs)
    assert any("disagrees" in e for e in errs)


@pytest.mark.parametrize(
    "upstream,expected",
    [
        ({"license": "https://choosealicense.com/licenses/cc-by-sa-4.0/"}, ["cc-by-sa-4.0"]),
        ({"license": ["https://spdx.org/licenses/MIT.html", "apache-2.0"]}, ["mit", "apache-2.0"]),
        ({"license": {"@id": "https://spdx.org/licenses/CC0-1.0.html"}}, ["cc0-1.0"]),
        ({}, []),
    ],
)
def test_upstream_license_ids(upstream, expected):
    assert upstream_license_ids(upstream) == expected


def test_compare_license():
    up = {"license": "https://choosealicense.com/licenses/mit/"}
    assert compare_license("MIT", up) == "agree"
    assert compare_license("CC-BY-4.0", up) == "disagree"
    assert compare_license("Apache-2.0 AND MIT", {"license": ["mit", "apache-2.0"]}) == "agree"
    assert compare_license("MIT", None) == "missing"
    assert compare_license("MIT", {"name": "x"}) == "missing"


def test_cli_export_croissant(capsys):
    assert cli_main(["export", "--format", "croissant"]) == 0
    out = json.loads(capsys.readouterr().out)
    catalog = load_catalog()
    n_datasets = sum(1 for e in catalog["entries"] if e["category"] == "dataset")
    assert len(out) == n_datasets == 38
    assert all(r["@type"] == "sc:Dataset" for r in out)


def test_mlcroissant_validates_export_when_installed(records):
    mlc = pytest.importorskip("mlcroissant")
    import tempfile

    rec = next(r for r in records if r["atlas:id"] == "lab-bench")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(rec, fh)
    mlc.Dataset(jsonld=fh.name)  # raises on validation errors
