"""Tests for public laboratory operation/execution log registry entries and 8-family query helpers."""

from __future__ import annotations

import jsonschema
import pytest

import autolab_wire
from lab_atlas.catalog import (
    REPO_ROOT,
    RESOURCE_DIR,
    load_catalog,
    load_schema,
    validate_catalog,
)
from lab_atlas.log_datasets import (
    EXCLUDED_UNLICENSED_LOG_SOURCES,
    LAB_LOG_FAMILIES,
    LAB_LOG_FAMILY_DESCRIPTIONS,
    LOG_ENTRY_TAXONOMY,
    LabLogDatasetRecord,
    check_log_source_admissibility,
    is_excluded_unlicensed_log_source,
    list_lab_log_datasets,
    summarize_lab_log_families,
)
from lab_atlas.render import check_readme_sync

PUBLIC_LAB_LOG_SPECS: dict[str, tuple[str, str, bool, list[str]]] = {
    "chemotion-files-eln": (
        "https://zenodo.org/records/10577628",
        "CC-BY-4.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "chemotion-repository-reactions": (
        "https://www.chemotion-repository.net/api/v1/public/reactions",
        "CC-BY-SA-4.0",
        True,
        ["train_academic", "eval_only"],
    ),
    "chemputer-modular-xdl-logs": (
        "https://zenodo.org/records/15080399",
        "CC-BY-4.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "sdl-thinfilm-campaign-logs": (
        "https://zenodo.org/records/16901298",
        "CC-BY-4.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "sdl-aunp-autonomous-logs": (
        "https://zenodo.org/records/17786205",
        "CC-BY-4.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "scatterlab-sdl-campaign": (
        "https://github.com/AndySAnker/scatterlab-2026-tspdf-target-scattering",
        "Apache-2.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "indpensim-fermentation-logs": (
        "https://data.mendeley.com/datasets/pdnjz7zz5x/1",
        "CC-BY-4.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "indpensim-bench": (
        "https://zenodo.org/records/24544536",
        "Apache-2.0",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "plateshuttle-workcell-logs": (
        "https://zenodo.org/records/15357369",
        "MIT",
        True,
        ["train_commercial", "train_academic", "eval_only"],
    ),
    "alabos": (
        "https://github.com/CederGroupHub/alabos",
        "MIT",
        True,
        ["tool_integration"],
    ),
}


def test_public_lab_log_entries_registered_and_synced() -> None:
    """Verify all 10 public lab-log entries + Bluesky BSD-3-Clause pass schema, SPDX, and README sync."""
    catalog = load_catalog()
    schema = load_schema()

    jsonschema.Draft202012Validator(schema).validate(catalog)
    assert validate_catalog(catalog) == []
    assert check_readme_sync(REPO_ROOT / "README.md", catalog) is True
    assert (REPO_ROOT / "atlas.json").read_text(encoding="utf-8") == (
        RESOURCE_DIR / "atlas.json"
    ).read_text(encoding="utf-8")

    by_id = {e["id"]: e for e in catalog["entries"]}
    for entry_id, (expected_url, expected_spdx, expected_comm, expected_purposes) in PUBLIC_LAB_LOG_SPECS.items():
        assert entry_id in by_id, f"Missing public lab-log entry {entry_id}"
        entry = by_id[entry_id]
        urls = [item["url"] for item in entry["links"]]
        assert expected_url in urls
        assert entry["spdx_license"] == expected_spdx
        assert entry["commercial_use_ok"] is expected_comm
        assert entry["allowed_purposes"] == expected_purposes

    # Case 002 Zenodo DOI/record is linked under chemotion-files-eln
    chemotion_urls = [item["url"] for item in by_id["chemotion-files-eln"]["links"]]
    assert "https://zenodo.org/records/10890293" in chemotion_urls

    # Bluesky RunEngine event-model stream is indexed under BSD-3-Clause
    assert "bluesky" in by_id
    assert by_id["bluesky"]["spdx_license"] == "BSD-3-Clause"
    assert "https://github.com/bluesky/bluesky" in [
        item["url"] for item in by_id["bluesky"]["links"]
    ]
    assert "Bluesky Event-Model JSONL" in by_id["bluesky"]["protocol_formats"]


def test_opentrons_protocols_unasserted_license_fail_closed_exclusion() -> None:
    """Document and enforce fail-closed exclusion of `Opentrons/Protocols` (`UNASSERTED`/`None` license).

    `Opentrons/opentrons` (`opentrons-python-api-v2`) is licensed under `Apache-2.0`, whereas the
    separate community library repository `https://github.com/Opentrons/Protocols` has no top-level
    `LICENSE` file (`license: None` / SPDX `NOASSERTION` on GitHub). It must NEVER be registered as
    `MIT` or `Apache-2.0` in `atlas.json` and must be rejected fail-closed by log-source admissibility.
    """
    catalog = load_catalog()
    for entry in catalog["entries"]:
        assert entry["id"] != "opentrons-protocols"
        for link in entry["links"]:
            assert not link["url"].lower().startswith("https://github.com/opentrons/protocols"), (
                f"Unlicensed Opentrons/Protocols URL leaked into entry {entry['id']}"
            )

    assert "opentrons-protocols" in EXCLUDED_UNLICENSED_LOG_SOURCES
    for candidate in (
        "opentrons-protocols",
        "Opentrons/Protocols",
        "https://github.com/Opentrons/Protocols",
        "https://github.com/Opentrons/Protocols/tree/master/protocols/1234-pcr",
    ):
        excluded, info = is_excluded_unlicensed_log_source(candidate)
        assert excluded is True
        assert info is not None
        assert info.upstream_spdx == "NOASSERTION"

        ok_comm, reason_comm = check_log_source_admissibility(
            candidate, commercial_only=True, catalog=catalog
        )
        assert ok_comm is False
        assert "BLOCKED_UNLICENSED_SOURCE" in reason_comm

        ok_acad, reason_acad = check_log_source_admissibility(
            candidate, commercial_only=False, catalog=catalog
        )
        assert ok_acad is False
        assert "BLOCKED_UNLICENSED_SOURCE" in reason_acad

    # Meanwhile, Opentrons/opentrons (`Apache-2.0`) remains admissible
    ok_ot, reason_ot = check_log_source_admissibility(
        "https://github.com/Opentrons/opentrons", commercial_only=True, catalog=catalog
    )
    assert ok_ot is True and reason_ot == "ok"

    # Wire node also halts training on NOASSERTION Opentrons/Protocols packet
    halted_pkt = autolab_wire.process_packet(
        {
            "resource_url": "https://github.com/Opentrons/Protocols",
            "license_class": "NOASSERTION",
            "for_training": True,
            "commercial": True,
        }
    )
    assert halted_pkt["halted"] is True
    assert halted_pkt["halt_reason"] == "L5_ATLAS_LICENSE_OR_URL_BLOCK"


def test_list_lab_log_datasets_across_all_8_families_and_commercial_filter() -> None:
    """Verify `list_lab_log_datasets` covers all 8 families and enforces commercial_only gating."""
    catalog = load_catalog()
    assert len(LAB_LOG_FAMILIES) == 8
    assert set(LAB_LOG_FAMILIES) == set(LAB_LOG_FAMILY_DESCRIPTIONS)

    all_records = list_lab_log_datasets(commercial_only=False, catalog=catalog)
    assert len(all_records) == len(LOG_ENTRY_TAXONOMY)
    all_ids = {rec.id for rec in all_records}
    assert set(PUBLIC_LAB_LOG_SPECS).issubset(all_ids)
    assert "bluesky" in all_ids

    # Every one of the 8 families has coverage both overall and under commercial_only=True
    full_summary = summarize_lab_log_families(commercial_only=False, catalog=catalog)
    comm_summary = summarize_lab_log_families(commercial_only=True, catalog=catalog)
    for fam in LAB_LOG_FAMILIES:
        assert len(full_summary[fam]) >= 2, f"Expected >=2 entries in family {fam}"
        assert len(comm_summary[fam]) >= 1, f"Expected >=1 commercial-safe entry in family {fam}"

    comm_records = list_lab_log_datasets(commercial_only=True, catalog=catalog)
    comm_ids = {rec.id for rec in comm_records}

    # Share-alike, non-commercial, and eval_only entries are strictly excluded when commercial_only=True
    for restricted_id in (
        "chemotion-repository-reactions",
        "open-reaction-database",
        "elabftw",
        "finebio",
        "bioprobench",
        "dcase-task2-asd",
    ):
        assert restricted_id in all_ids
        assert restricted_id not in comm_ids

    # Permissive lab-log entries remain available under commercial_only=True
    for permissive_id in (
        "chemotion-files-eln",
        "chemputer-modular-xdl-logs",
        "sdl-thinfilm-campaign-logs",
        "sdl-aunp-autonomous-logs",
        "scatterlab-sdl-campaign",
        "indpensim-fermentation-logs",
        "indpensim-bench",
        "plateshuttle-workcell-logs",
        "alabos",
        "bluesky",
    ):
        assert permissive_id in comm_ids

    # Primary-only partitioning assigns each classified entry once across the 8 families
    primary_summary = summarize_lab_log_families(primary_only=True, catalog=catalog)
    flattened_primary = [eid for ids in primary_summary.values() for eid in ids]
    assert len(flattened_primary) == len(set(flattened_primary)) == len(LOG_ENTRY_TAXONOMY)

    # Software toggle and typed serialization
    datasets_only = list_lab_log_datasets(include_software=False, catalog=catalog)
    assert all(rec.category != "software" for rec in datasets_only)
    sample_rec: LabLogDatasetRecord = comm_records[0]
    assert sample_rec["id"] == sample_rec.id
    serialized = sample_rec.to_dict()
    assert serialized["id"] == sample_rec.id
    assert serialized["commercial_train_ok"] is True

    with pytest.raises(ValueError, match="Unknown log_family"):
        list_lab_log_datasets(log_family="nonexistent_family", catalog=catalog)


def test_autolab_wire_gating_for_public_lab_log_urls() -> None:
    """Verify wire node enforces share-alike block on Chemotion API while permitting CC-BY-4.0/MIT/Apache-2.0 logs."""
    # Chemotion Repository API (`CC-BY-SA-4.0`) blocks commercial training even if caller claims MIT
    chemotion_comm = autolab_wire.process_packet(
        {
            "resource_url": "https://www.chemotion-repository.net/api/v1/public/reactions",
            "license_class": "MIT",
            "for_training": True,
            "commercial": True,
        }
    )
    assert chemotion_comm["halted"] is True
    assert chemotion_comm["halt_reason"] == "L5_ATLAS_LICENSE_OR_URL_BLOCK"
    assert chemotion_comm["platform_grounding"]["effective_license_class"] == "share_alike"

    chemotion_acad = autolab_wire.process_packet(
        {
            "resource_url": "https://www.chemotion-repository.net/api/v1/public/reactions",
            "license_class": "MIT",
            "for_training": True,
            "commercial": False,
        }
    )
    assert chemotion_acad["halted"] is False
    assert chemotion_acad["platform_grounding"]["license_ok"] is True

    for permissive_url in (
        "https://zenodo.org/records/10577628",
        "https://zenodo.org/records/15080399",
        "https://zenodo.org/records/16901298",
        "https://zenodo.org/records/17786205",
        "https://zenodo.org/records/24544536",
        "https://zenodo.org/records/15357369",
        "https://data.mendeley.com/datasets/pdnjz7zz5x/1",
    ):
        pkt = autolab_wire.process_packet(
            {
                "resource_url": permissive_url,
                "license_class": "CC-BY-4.0",
                "for_training": True,
                "commercial": True,
            }
        )
        assert pkt["halted"] is False, f"Unexpected halt on permissive URL {permissive_url}"
        assert pkt["platform_grounding"]["license_ok"] is True
