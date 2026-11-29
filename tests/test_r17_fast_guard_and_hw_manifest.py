"""Round 17 (`R17`) tests for `FastAtlasPolicyGuard`, URL/DOI/arXiv/HF fastpaths, and robot calibration gate."""

from __future__ import annotations

import copy
import itertools
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import autolab_wire
from lab_atlas import (
    LICENSE_CLASSES_ORDERED,
    POLICY_160_LUT,
    FastAtlasPolicyGuard,
    check_atlas_resource_policy,
    compile_url_prefix_index,
    compute_labware_definition_sha256,
    extract_provenance_slugs,
    get_default_fast_guard,
    is_https_public_url_fast,
    load_catalog,
    match_url_prefixes,
    validate_url_target,
    verify_robot_calibration_manifest,
)
from lab_atlas.linkcheck import SecurityValidationError
from tests.test_audit_33_36 import _build_eval_only_url_variants


# ============================================================================
# 1. Pre-Compiled Provenance & Canary Batch Guard (`FastAtlasPolicyGuard`)
# ============================================================================


def test_fast_guard_blocks_all_43_and_177_eval_only_url_alias_traps_with_100_pct_wire_parity() -> None:
    """Every equivalent URL variant (43 canonical + all 177 catalog variants) halts training identically."""
    guard = get_default_fast_guard()
    variants = _build_eval_only_url_variants()
    assert len(variants) >= 43

    # Verify the first 43 canonical traps AND the full variant matrix
    for idx, (_entry_id, _kind, trap_url) in enumerate(variants):
        for commercial in (False, True):
            pkt = {
                "resource_url": trap_url,
                "license_class": "MIT",
                "for_training": True,
                "commercial": commercial,
            }
            verdict = guard.audit_row(pkt)
            wire = autolab_wire.process_packet(pkt)

            assert verdict.allowed is False, f"Trap #{idx} ({trap_url}) slipped through FastAtlasPolicyGuard"
            assert verdict.effective_license_class == "eval_only"
            assert verdict.policy_violation == "eval_only_contamination_guard"
            assert wire["halted"] is True
            assert wire["platform_grounding"]["effective_license_class"] == verdict.effective_license_class
            assert wire["platform_grounding"]["policy_violation"] == verdict.policy_violation

        # Pure evaluation (for_training=False) with valid SPDX remains allowed
        eval_pkt = {
            "resource_url": trap_url,
            "license_class": "eval_only",
            "for_training": False,
            "commercial": True,
        }
        assert guard.audit_row(eval_pkt).allowed is True


@pytest.mark.parametrize(
    ("raw_license", "for_training", "expected_violation"),
    [
        (None, True, "malformed_packet_fields(license_class)"),
        ("", True, "malformed_packet_fields(license_class)"),
        ("   ", False, "malformed_packet_fields(license_class)"),
        ("UNASSERTED", True, "explicit_spdx_license"),
        ("UNASSERTED", False, "explicit_spdx_license"),
        ("UnknownCustom-9.9", False, "explicit_spdx_license"),
        ("NOASSERTION", True, "academic_training_license_guard"),
        ("NONE", True, "academic_training_license_guard"),
        ("LicenseRef-Per-Article", True, "academic_training_license_guard"),
        ("LicenseRef-Proprietary", True, "academic_training_license_guard"),
    ],
)
def test_fast_guard_rejects_missing_unasserted_and_non_trainable_licenses_fail_closed(
    raw_license: str | None,
    for_training: bool,
    expected_violation: str,
) -> None:
    """Missing, UNASSERTED, NOASSERTION, NONE, and unverified LicenseRef fail closed identically to wire."""
    guard = get_default_fast_guard()
    pkt: dict[str, Any] = {
        "resource_url": "https://example.org/unindexed-wetlab-dataset.parquet",
        "license_class": raw_license,
        "for_training": for_training,
        "commercial": False,
    }
    verdict = guard.audit_row(pkt)
    wire = autolab_wire.process_packet(pkt)

    assert verdict.allowed is False
    assert verdict.policy_violation == expected_violation
    assert wire["halted"] is True
    assert wire["platform_grounding"]["policy_violation"] == verdict.policy_violation
    assert wire["platform_grounding"]["effective_license_class"] == verdict.effective_license_class

    # Omitting license_class completely on an unindexed URL also fails closed with explicit_spdx_license
    omitted = {"resource_url": "https://example.org/unindexed-wetlab-dataset.parquet", "for_training": False}
    v_omit = guard.audit_row(omitted)
    assert v_omit.allowed is False
    assert v_omit.policy_violation == "explicit_spdx_license"


def test_provenance_slug_extractors_and_side_channel_doi_arxiv_hf_canary_catching() -> None:
    """Verify arXiv/DOI/HuggingFace/GitHub slug normalization and disguised mirror URL catching."""
    s_arxiv = extract_provenance_slugs("https://export.arxiv.org/pdf/2407.10362v3.pdf")
    assert s_arxiv.arxiv_id == "2407.10362"
    assert s_arxiv.doi == "10.48550/arxiv.2407.10362"

    s_bare_arxiv = extract_provenance_slugs("arXiv:2310.10632v2")
    assert s_bare_arxiv.arxiv_id == "2310.10632"

    s_doi = extract_provenance_slugs("https://dx.doi.org/10.48550/arXiv.2310.10632v1")
    assert s_doi.doi == "10.48550/arxiv.2310.10632"
    assert s_doi.arxiv_id == "2310.10632"

    s_hf = extract_provenance_slugs(
        "https://datasets-server.huggingface.co/rows?dataset=FutureHouse%2FLAB-Bench.git&split=test"
    )
    assert s_hf.hf_dataset_slug == "futurehouse/lab-bench"

    s_gh = extract_provenance_slugs(
        "https://raw.githubusercontent.com/Future-House/LAB-Bench/main/README.md"
    )
    assert s_gh.github_repo == "future-house/lab-bench"

    # Even if a row uses a mirror S3/CDN URL, supplying DOI / arXiv / HF provenance catches eval_only!
    guard = get_default_fast_guard()
    for extra_field, extra_val in (
        ("doi", "10.48550/arXiv.2310.10632v2"),
        ("arxiv_id", "2310.10632v4"),
        ("huggingface_id", "FutureHouse/LAB-Bench.git"),
    ):
        disguised_row = {
            "resource_url": "https://cdn.mirror-storage.org/bucket/shard-0001.parquet",
            "license_class": "MIT",
            "for_training": True,
            "commercial": False,
            extra_field: extra_val,
        }
        v = guard.audit_row(disguised_row)
        assert v.allowed is False
        assert v.effective_license_class == "eval_only"
        assert v.policy_violation == "eval_only_contamination_guard"


def test_lean_160_lut_and_5000_row_differential_parity_against_autolab_wire() -> None:
    """Exhaustively check 160-state Lean LUT and 5,000 diverse rows across row, batch, columnar, and wire."""
    for h, np, sk, (r_idx, lc), ft, cm in itertools.product(
        (False, True),
        (False, True),
        (False, True),
        enumerate(LICENSE_CLASSES_ORDERED),
        (False, True),
        (False, True),
    ):
        idx = (((((int(h) * 2 + int(np)) * 2 + int(sk)) * 5 + r_idx) * 2 + int(ft)) * 2) + int(cm)
        expected = check_atlas_resource_policy(
            https_only=h,
            no_private_ip=np,
            spdx_known=sk,
            license_class=lc,
            for_training=ft,
            commercial=cm,
        )
        assert POLICY_160_LUT[idx] == expected

    catalog = load_catalog()
    guard = FastAtlasPolicyGuard(catalog)
    variants = _build_eval_only_url_variants()
    compiled_idx = compile_url_prefix_index(catalog["entries"])
    linear_prefixes = list(compiled_idx.url_prefixes)

    urls = (
        [v[2] for v in variants[:50]]
        + [e["links"][0]["url"] for e in catalog["entries"]]
        + [
            "https://github.com/Future-House/other-repo",
            "https://tecan.com/products/fluent-control",
            "https://example.org/clean-corpus/v1",
            "http://github.com/yaniguan/stepbot",
            "https://127.0.0.1:8080/internal",
            "https://[::ffff:127.0.0.1]/mcp",
            "https://0x7f000001/ssrf",
        ]
    )
    licenses: list[Any] = [
        "MIT",
        "Apache-2.0",
        "CC-BY-SA-4.0",
        "CC-BY-NC-4.0",
        "MIT OR CC-BY-NC-4.0",
        "MIT AND CC-BY-NC-4.0",
        "Apache-2.0 WITH LLVM-exception",
        "NOASSERTION",
        "UNASSERTED",
        "",
        None,
        123,
    ]

    # Verify CompiledUrlPrefixIndex matches linear prefix scan on every URL
    for u in urls:
        assert [e["id"] for e in match_url_prefixes(u, compiled_idx)] == [
            e["id"] for e in match_url_prefixes(u, linear_prefixes)
        ]
        # Verify fast SSRF helper parity with validate_url_target
        try:
            validate_url_target(u, require_https=True, resolve_dns=False)
            ref_safe = u.startswith("https://")
        except SecurityValidationError:
            ref_safe = False
        assert is_https_public_url_fast(u) is ref_safe

    rows: list[dict[str, Any]] = []
    for i in range(5_000):
        pkt: dict[str, Any] = {
            "resource_url": urls[i % len(urls)],
            "for_training": (i % 3 != 0),
            "commercial": (i % 2 == 0),
        }
        if i % 7 != 0:
            pkt["license_class"] = licenses[i % len(licenses)]
        if i % 13 == 0:
            pkt["parent_licenses"] = ["MIT", "LicenseRef-EvalOnly-Canary" if i % 26 == 0 else "CC-BY-4.0"]
        elif i % 97 == 0:
            pkt["parent_licenses"] = "malformed_not_a_list"
        if i % 113 == 0:
            pkt["for_training"] = "not_a_bool"
        rows.append(pkt)

    batch_rep = guard.audit_batch(rows)
    assert batch_rep.total_rows == 5_000
    assert batch_rep.allowed_count + batch_rep.blocked_count == 5_000

    for i, pkt in enumerate(rows):
        wire_out = autolab_wire.process_packet(pkt)
        row_verdict = guard.audit_row(pkt)
        wire_ok = not wire_out["halted"]
        wire_cls = wire_out["platform_grounding"]["effective_license_class"]
        wire_viol = wire_out["platform_grounding"]["policy_violation"]

        assert batch_rep.allowed_mask[i] is wire_ok
        assert batch_rep.effective_classes[i] == wire_cls
        assert batch_rep.violations[i] == wire_viol
        assert row_verdict.allowed is wire_ok
        assert row_verdict.effective_license_class == wire_cls
        assert row_verdict.policy_violation == wire_viol


def test_50k_batch_provenance_screening_exceeds_100k_rows_per_sec() -> None:
    """Verify FastAtlasPolicyGuard screens 50,000 provenance rows well above 100,000 rows/sec."""
    catalog = load_catalog()
    guard = FastAtlasPolicyGuard(catalog)
    variants = _build_eval_only_url_variants()
    url_pool = [v[2] for v in variants] + [e["links"][0]["url"] for e in catalog["entries"]]
    lic_pool = ("MIT", "Apache-2.0", "CC-BY-4.0", "CC-BY-NC-4.0", "MIT OR Apache-2.0", "NOASSERTION")

    rows = [
        {
            "resource_url": url_pool[i % len(url_pool)],
            "license_class": lic_pool[i % len(lic_pool)],
            "for_training": True,
            "commercial": (i % 2 == 0),
        }
        for i in range(50_000)
    ]
    guard.audit_batch(rows[:200])
    t0 = time.perf_counter()
    report = guard.audit_batch(rows)
    elapsed = time.perf_counter() - t0
    rows_per_sec = 50_000 / elapsed

    assert report.total_rows == 50_000
    assert rows_per_sec > 100_000.0, f"Expected > 100,000 rows/sec, measured {rows_per_sec:,.1f}"


# ============================================================================
# 2. Hardware Robot Calibration & Labware Provenance Manifest Gate
# ============================================================================


def _valid_flex_manifest() -> dict[str, Any]:
    custom_def = {
        "namespace": "autolab_custom",
        "parameters": {"loadName": "autolab_96_vbottom_250ul", "isTiprack": False},
        "dimensions": {"xDimension": 127.76, "yDimension": 85.48, "zDimension": 14.5},
        "wells": {"A1": {"totalLiquidVolume": 250.0, "z": 2.8}},
    }
    digest = compute_labware_definition_sha256(custom_def)
    return {
        "platform_id": "opentrons_flex",
        "firmware_version": "7.3.1",
        "api_level": "2.20",
        "deck_calibration": {
            "age_hours": 12.0,
            "status": "ok",
            "homing_verified": True,
            "residual_rms_mm": 0.15,
        },
        "pipettes": [
            {
                "mount": "left",
                "serial_number": "P1KSV3420261101",
                "certificate_id": "OT-ISO8655-2026-0412",
                "certificate_sha256": "1a2b3c4d" * 8,
                "calibrated": True,
                "tip_length_calibrated": True,
                "calibration_age_hours": 96.0,
                "min_volume_ul": 5.0,
                "max_volume_ul": 1000.0,
                "gravimetric_cv_pct": 0.9,
                "systematic_error_pct": -1.2,
            }
        ],
        "labware": [
            {
                "load_name": "autolab_96_vbottom_250ul",
                "namespace": "autolab_custom",
                "is_custom": True,
                "geometry_verified": True,
                "slot": 4,
                "well_count": 96,
                "max_well_volume_ul": 250.0,
                "dimensions_mm": {
                    "x_mm": 127.76,
                    "y_mm": 85.48,
                    "z_mm": 14.5,
                    "z_bottom_mm": 2.8,
                },
                "definition": custom_def,
                "sha256": f"sha256:{digest}",
            }
        ],
    }


def test_valid_robot_calibration_manifest_and_exact_age_boundary_pass() -> None:
    """Valid calibrated manifest passes, including exact boundary age_hours == max_calibration_age_hours."""
    manifest = _valid_flex_manifest()
    manifest["deck_calibration"]["age_hours"] = 24.0
    dec = verify_robot_calibration_manifest(
        manifest,
        max_calibration_age_hours=24.0,
        min_firmware_version="7.2.0",
    )
    assert dec.allowed is True
    assert dec.status == "PASS"
    assert dec.rule_violated is None
    assert dec.platform_id == "opentrons_flex"
    assert dec.deck_calibration_age_hours == 24.0
    assert dec.verified_pipette_serials == ("P1KSV3420261101",)
    assert dec.verified_labware_ids == ("autolab_96_vbottom_250ul",)
    assert len(dec.manifest_sha256) == 64

    # ISO-8601 calibrated_at timestamp calculation
    now = datetime(2026, 11, 29, 18, 0, 0, tzinfo=timezone.utc)
    iso_manifest = _valid_flex_manifest()
    del iso_manifest["deck_calibration"]["age_hours"]
    iso_manifest["deck_calibration"]["calibrated_at"] = (now - timedelta(hours=8)).isoformat()
    dec_iso = verify_robot_calibration_manifest(iso_manifest, max_calibration_age_hours=24.0, now_utc=now)
    assert dec_iso.allowed is True
    assert dec_iso.deck_calibration_age_hours == pytest.approx(8.0)

    # Flow/batch Chemputer reactor without pipettes passes when labware/glassware & firmware are verified
    chemputer_manifest = _valid_flex_manifest()
    chemputer_manifest["platform_id"] = "chemputer"
    chemputer_manifest["api_level"] = "XDL-2.0"
    chemputer_manifest["pipettes"] = []
    chemputer_manifest["labware"][0]["slot"] = "reactor_1"
    dec_chem = verify_robot_calibration_manifest(chemputer_manifest)
    assert dec_chem.allowed is True
    assert dec_chem.platform_id == "chemputer"


def test_calibration_manifest_safe_hold_on_expired_deck_or_pipette_or_unhomed_gantry() -> None:
    """Expired deck/pipette calibration or unverified gantry homing triggers fail-closed SAFE_HOLD."""
    # 1. Deck calibration age > max_calibration_age_hours -> SAFE_HOLD
    m_deck_exp = _valid_flex_manifest()
    m_deck_exp["deck_calibration"]["age_hours"] = 24.01
    dec = verify_robot_calibration_manifest(m_deck_exp, max_calibration_age_hours=24.0)
    assert dec.allowed is False
    assert dec.status == "SAFE_HOLD"
    assert dec.rule_violated == "expired_deck_calibration"

    # 2. ISO-8601 timestamp older than 24h -> SAFE_HOLD
    now = datetime(2026, 11, 29, 18, 0, 0, tzinfo=timezone.utc)
    m_iso_exp = _valid_flex_manifest()
    del m_iso_exp["deck_calibration"]["age_hours"]
    m_iso_exp["deck_calibration"]["calibrated_at"] = (now - timedelta(hours=30)).isoformat()
    dec_iso = verify_robot_calibration_manifest(m_iso_exp, max_calibration_age_hours=24.0, now_utc=now)
    assert dec_iso.allowed is False
    assert dec_iso.status == "SAFE_HOLD"
    assert dec_iso.rule_violated == "expired_deck_calibration"

    # 3. Unhomed gantry -> SAFE_HOLD
    m_unhomed = _valid_flex_manifest()
    m_unhomed["deck_calibration"]["homing_verified"] = False
    dec_unhomed = verify_robot_calibration_manifest(m_unhomed)
    assert dec_unhomed.allowed is False
    assert dec_unhomed.status == "SAFE_HOLD"
    assert dec_unhomed.rule_violated == "uncalibrated_deck_state"

    # 4. Excessive deck RMS residual -> SAFE_HOLD
    m_rms = _valid_flex_manifest()
    m_rms["deck_calibration"]["residual_rms_mm"] = 0.85
    dec_rms = verify_robot_calibration_manifest(m_rms, max_deck_rms_mm=0.5)
    assert dec_rms.allowed is False
    assert dec_rms.status == "SAFE_HOLD"
    assert dec_rms.rule_violated == "excessive_deck_calibration_residual"

    # 5. Missing tip-length calibration -> SAFE_HOLD
    m_tip = _valid_flex_manifest()
    m_tip["pipettes"][0]["tip_length_calibrated"] = False
    dec_tip = verify_robot_calibration_manifest(m_tip)
    assert dec_tip.allowed is False
    assert dec_tip.status == "SAFE_HOLD"
    assert dec_tip.rule_violated == "missing_tip_length_calibration"

    # 6. Expired pipette gravimetric calibration -> SAFE_HOLD
    m_pip_exp = _valid_flex_manifest()
    m_pip_exp["pipettes"][0]["calibration_age_hours"] = 900.0
    dec_pip = verify_robot_calibration_manifest(m_pip_exp, max_pipette_calibration_age_hours=720.0)
    assert dec_pip.allowed is False
    assert dec_pip.status == "SAFE_HOLD"
    assert dec_pip.rule_violated == "expired_pipette_calibration"


def test_calibration_manifest_blocks_missing_digest_tampered_labware_unverified_geometry_and_bad_firmware() -> None:
    """Missing/tampered labware SHA-256, unverified geometry, missing cert, and bad firmware BLOCK."""
    # 1. Missing or zero-placeholder labware SHA-256 -> BLOCK
    for bad_sha in (None, "", "NOASSERTION", "deadbeef", "0" * 64):
        m = _valid_flex_manifest()
        m["labware"][0]["sha256"] = bad_sha
        dec = verify_robot_calibration_manifest(m)
        assert dec.allowed is False
        assert dec.status == "BLOCK"
        assert dec.rule_violated == "missing_labware_sha256"

    # 2. Labware JSON payload tampered after SHA-256 signing -> BLOCK
    m_tampered = _valid_flex_manifest()
    m_tampered["labware"][0]["definition"]["wells"]["A1"]["z"] = 0.2
    dec_tamp = verify_robot_calibration_manifest(m_tampered)
    assert dec_tamp.allowed is False
    assert dec_tamp.status == "BLOCK"
    assert dec_tamp.rule_violated == "labware_digest_mismatch"

    # 3. Trusted registry SHA-256 mismatch or strict allowlist miss -> BLOCK
    m_reg = _valid_flex_manifest()
    dec_reg = verify_robot_calibration_manifest(
        m_reg,
        trusted_labware_digests={"autolab_96_vbottom_250ul": "f" * 64},
    )
    assert dec_reg.allowed is False
    assert dec_reg.status == "BLOCK"
    assert dec_reg.rule_violated == "labware_digest_mismatch"

    dec_strict = verify_robot_calibration_manifest(
        m_reg,
        trusted_labware_digests={"other_plate": "f" * 64},
        strict_trusted_labware_allowlist=True,
    )
    assert dec_strict.allowed is False
    assert dec_strict.status == "BLOCK"
    assert dec_strict.rule_violated == "labware_digest_mismatch"

    # 4. Unverified custom labware geometry or floor-piercing z_bottom_mm >= z_mm -> BLOCK
    m_unver = _valid_flex_manifest()
    m_unver["labware"][0]["geometry_verified"] = False
    dec_unver = verify_robot_calibration_manifest(m_unver)
    assert dec_unver.allowed is False
    assert dec_unver.status == "BLOCK"
    assert dec_unver.rule_violated == "unverified_labware_geometry"

    m_pierce = _valid_flex_manifest()
    m_pierce["labware"][0]["dimensions_mm"]["z_bottom_mm"] = 15.0  # >= z_mm (14.5)
    dec_pierce = verify_robot_calibration_manifest(m_pierce)
    assert dec_pierce.allowed is False
    assert dec_pierce.status == "BLOCK"
    assert dec_pierce.rule_violated == "unverified_labware_geometry"

    # 5. Missing pipette serial certificate or out-of-spec CV -> BLOCK
    m_nocert = _valid_flex_manifest()
    m_nocert["pipettes"][0]["certificate_sha256"] = None
    dec_nocert = verify_robot_calibration_manifest(m_nocert)
    assert dec_nocert.allowed is False
    assert dec_nocert.status == "BLOCK"
    assert dec_nocert.rule_violated == "missing_pipette_certificate"

    m_cv = _valid_flex_manifest()
    m_cv["pipettes"][0]["gravimetric_cv_pct"] = 6.5
    dec_cv = verify_robot_calibration_manifest(m_cv, max_gravimetric_cv_pct=3.0)
    assert dec_cv.allowed is False
    assert dec_cv.status == "BLOCK"
    assert dec_cv.rule_violated == "pipette_accuracy_out_of_spec"

    # 6. Incompatible / revoked firmware or API version mismatch -> BLOCK
    m_old_fw = _valid_flex_manifest()
    m_old_fw["firmware_version"] = "7.1.9"
    dec_fw = verify_robot_calibration_manifest(m_old_fw, min_firmware_version="7.2.0")
    assert dec_fw.allowed is False
    assert dec_fw.status == "BLOCK"
    assert dec_fw.rule_violated == "firmware_version_incompatible"

    dec_revoked = verify_robot_calibration_manifest(
        _valid_flex_manifest(),
        revoked_firmware_versions=("7.3.1",),
    )
    assert dec_revoked.allowed is False
    assert dec_revoked.status == "BLOCK"
    assert dec_revoked.rule_violated == "firmware_version_incompatible"

    m_bad_api = _valid_flex_manifest()
    m_bad_api["api_level"] = "2.14"  # Flex requires >= 2.20
    dec_api = verify_robot_calibration_manifest(m_bad_api)
    assert dec_api.allowed is False
    assert dec_api.status == "BLOCK"
    assert dec_api.rule_violated == "firmware_version_incompatible"

    # 7. NaN / Inf / negative age_hours and BLOCK escalation over SAFE_HOLD
    for bad_age in (math.nan, math.inf, -2.0, True):
        m_nan = _valid_flex_manifest()
        m_nan["deck_calibration"]["age_hours"] = bad_age
        dec_nan = verify_robot_calibration_manifest(m_nan)
        assert dec_nan.allowed is False
        assert dec_nan.status == "BLOCK"

    m_both = _valid_flex_manifest()
    m_both["deck_calibration"]["age_hours"] = 48.0  # SAFE_HOLD
    m_both["labware"][0]["sha256"] = ""  # BLOCK
    dec_both = verify_robot_calibration_manifest(m_both)
    assert dec_both.allowed is False
    assert dec_both.status == "BLOCK"
    assert dec_both.rule_violated == "missing_labware_sha256"
    assert {v.severity for v in dec_both.violations} == {"SAFE_HOLD", "BLOCK"}


def test_autolab_wire_enforces_optional_calibration_manifest_gate() -> None:
    """Verify autolab_wire.process_packet gates execution on calibration_manifest when supplied."""
    valid_pkt = {
        "target_platform": "opentrons_flex",
        "resource_url": "https://github.com/yaniguan/stepbot",
        "license_class": "MIT",
        "for_training": False,
        "calibration_manifest": _valid_flex_manifest(),
    }
    res_ok = autolab_wire.process_packet(valid_pkt)
    assert res_ok["halted"] is False
    assert res_ok["calibration_verification"]["status"] == "PASS"

    hold_manifest = _valid_flex_manifest()
    hold_manifest["deck_calibration"]["age_hours"] = 72.0
    res_hold = autolab_wire.process_packet(dict(valid_pkt, calibration_manifest=hold_manifest))
    assert res_hold["halted"] is True
    assert res_hold["halt_reason"] == "L5_ATLAS_CALIBRATION_SAFE_HOLD"
    assert res_hold["trace"][-1]["status"] == "SAFE_HOLD"

    block_manifest = _valid_flex_manifest()
    block_manifest["labware"][0]["sha256"] = None
    res_block = autolab_wire.process_packet(dict(valid_pkt, calibration_manifest=block_manifest))
    assert res_block["halted"] is True
    assert res_block["halt_reason"] == "L5_ATLAS_CALIBRATION_BLOCK"
    assert res_block["trace"][-1]["status"] == "BLOCK"
