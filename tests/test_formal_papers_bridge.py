"""Unit tests for `lab_atlas.formal_papers_bridge` and `formal_papers_autolab_summary.json`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lab_atlas.formal_papers_bridge import (
    AUTOLAB_7_LAYER_IDS,
    DEFAULT_SUMMARY_PATH,
    STANDARD_LEAN_AXIOMS,
    evaluate_formal_paper_governance,
    evaluate_paper_record_governance,
    find_flagship_paper,
    get_corpus_overview,
    get_repo_utilization,
    list_all_layers_and_domains,
    load_formal_papers_summary,
    main,
    resolve_layer_or_domain,
)


def test_summary_resource_size_and_exact_v4_36_0_counts() -> None:
    assert DEFAULT_SUMMARY_PATH.is_file()
    size_bytes = DEFAULT_SUMMARY_PATH.stat().st_size
    assert size_bytes < 120_000, f"Expected < 120 KB summary JSON, got {size_bytes} bytes"

    summary = load_formal_papers_summary()
    ov = get_corpus_overview()
    assert ov["upstream"]["core_repo"] == "google-deepmind/formal-papers"
    assert ov["upstream"]["wrapper_spdx_license"] == "Apache-2.0"
    assert ov["upstream"]["pinned_tag"] == "v4.36.0"

    totals = ov["corpus_totals"]
    assert totals["released_opensource_papers"] == 24_205
    assert totals["defined_period_repositories"] == 42
    assert totals["released_period_repositories"] == 23
    assert totals["paperlib_module_count"] == 84_032
    assert totals["megatheorem_axiom_count"] == 3_579
    assert totals["lean_declaration_count"] == 12_489_984
    assert totals["autolab_utilizable_papers"] == 9_532
    assert totals["autolab_utilizable_theorems"] == 2_687_320

    buckets = summary["autolab_5_domain_buckets"]
    assert len(buckets) == 5
    assert sum(b["paper_count"] for b in buckets.values()) == 9_532
    assert sum(b["theorem_count"] for b in buckets.values()) == 2_687_320

    gov = ov["governance_posture"]
    assert tuple(gov["standard_lean_axioms"]) == STANDARD_LEAN_AXIOMS
    assert gov["axiom_tier_counts"] == {"standard": 5_053, "megatheorems": 82, "notes": 19_070}
    assert sum(gov["axiom_tier_counts"].values()) == 24_205
    assert gov["errata_and_disproof_counts"]["standard_zero_errata_papers"] == 5_053
    assert gov["errata_and_disproof_counts"]["has_errata_papers"] == 19_137
    assert gov["errata_and_disproof_counts"]["is_disproof_papers"] == 17_899
    assert sum(gov["source_license_counts_raw"].values()) == 24_205


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("L6 Epistemic", "L6_Epistemic"),
        ("l6", "L6_Epistemic"),
        ("L5 Executive/Scheduling", "L5_Executive_Scheduling"),
        ("scheduling", "L5_Executive_Scheduling"),
        ("L4 Twin/Verification", "L4_Twin_Verification"),
        ("l4", "L4_Twin_Verification"),
        ("L3 Post-Training", "L3_Post_Training"),
        ("rlvr", "L3_Post_Training"),
        ("L2/L1/L0 Embodied & Robotics", "L2_L1_L0_Embodied_Robotics"),
        ("l1", "L2_L1_L0_Embodied_Robotics"),
        ("Computational Chemistry & Materials", "Computational_Chemistry_Materials"),
        ("chem", "Computational_Chemistry_Materials"),
        ("Quantitative Biology & Reaction Networks", "Quantitative_Biology_Reaction_Networks"),
        ("qbio", "Quantitative_Biology_Reaction_Networks"),
    ],
)
def test_seven_autolab_layers_and_domains_resolution(query: str, expected_id: str) -> None:
    layers = list_all_layers_and_domains()
    assert tuple(x["layer_id"] for x in layers) == AUTOLAB_7_LAYER_IDS

    resolved = resolve_layer_or_domain(query)
    assert resolved["layer_id"] == expected_id
    assert resolved["paper_count"] > 0
    assert resolved["theorem_count"] > 0
    assert all(m.startswith("PaperLib.") for m in resolved["paperlib_modules"])
    assert len(resolved["flagship_papers"]) >= 2
    for fp in resolved["flagship_papers"]:
        assert fp["wrapper_spdx_license"] == "Apache-2.0"
        assert fp["source_spdx_license"] in ("CC-BY-4.0", "CC0-1.0")
        assert fp["arxiv_id"]
        assert fp["repo_path"].startswith("formal-papers-")

    with pytest.raises(KeyError):
        resolve_layer_or_domain("nonexistent_layer_99")


def test_repo_flagships_and_lookup() -> None:
    for repo_id in ("lab-verify", "assayfold", "stepbot", "WignerFlow", "lab-ask-why", "labbench-posttrain"):
        info = get_repo_utilization(repo_id)
        assert info["repo_id"] == repo_id
        assert len(info["flagship_papers"]) >= 2
        first_slug = info["flagship_papers"][0]["slug"]
        found = find_flagship_paper(first_slug)
        assert found is not None and found["slug"] == first_slug

    assert find_flagship_paper("arxiv-0000.00000") is None
    with pytest.raises(KeyError):
        get_repo_utilization("unknown-repo-xyz")


def test_fail_closed_dual_license_governance() -> None:
    for permissive_src in ("CC BY 4.0", "CC-BY-4.0", "CC0 1.0", "CC0-1.0", "Public Domain", "CC BY 3.0"):
        ok = evaluate_formal_paper_governance(
            wrapper_license="Apache-2.0",
            source_license=permissive_src,
            axiom_tier="standard",
            purpose="axiom_free_kernel_proof",
        )
        assert ok.allowed is True
        assert ok.effective_license_class == "permissive"
        assert ok.commercial_train_ok is True

    # Non-Apache-2.0 wrapper must fail closed
    bad_wrap = evaluate_formal_paper_governance(
        wrapper_license="NOASSERTION",
        source_license="CC-BY-4.0",
        axiom_tier="standard",
    )
    assert bad_wrap.allowed is False
    assert bad_wrap.rule_violated == "wrapper_license_not_apache2"

    # Non-commercial, NoDerivatives, unknown, missing, or closed-source works must fail closed
    for bad_src, expected_rule in (
        (None, "unknown_or_missing_source_license"),
        ("arXiv non-exclusive", "unknown_or_missing_source_license"),
        ("NOASSERTION", "academic_source_license_guard"),
        ("CC-BY-ND-4.0", "academic_source_license_guard"),
        ("CC-BY-NC-4.0", "commercial_source_license_guard"),
        ("CC-BY-SA-4.0", "commercial_source_license_guard"),
    ):
        dec = evaluate_formal_paper_governance(
            wrapper_license="Apache-2.0",
            source_license=bad_src,
            axiom_tier="standard",
            commercial=True,
        )
        assert dec.allowed is False
        assert dec.rule_violated == expected_rule

    closed = evaluate_formal_paper_governance(
        wrapper_license="Apache-2.0",
        source_license="CC-BY-4.0",
        is_opensource=False,
    )
    assert closed.allowed is False
    assert closed.rule_violated == "unreleased_or_closed_source_package"


def test_fail_closed_axiom_tier_and_errata_governance() -> None:
    # 1. Standard zero-errata paper passes axiom_free_kernel_proof
    clean = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        axiom_tier="standard",
        megatheorem_count=0,
        has_errata=False,
        is_disproof=False,
        lean_axioms=["propext", "Classical.choice", "Quot.sound"],
        purpose="axiom_free_kernel_proof",
    )
    assert clean.allowed is True
    assert clean.axiom_regime == "STANDARD_AXIOM_FREE"

    # 2. @[megatheorem]-backed paper MUST NEVER pass axiom_free_kernel_proof
    mega_blocked = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        axiom_tier="megatheorems",
        megatheorem_count=1,
        has_errata=False,
        purpose="axiom_free_kernel_proof",
        allow_megatheorems=True,
    )
    assert mega_blocked.allowed is False
    assert mega_blocked.rule_violated == "megatheorem_axiom_dependency_blocked"
    assert mega_blocked.requires_megatheorem_disclosure is True

    # Even if axiom_tier was mislabeled "standard", a megatheoremAx in lean_axioms is caught fail-closed
    mega_ax_list = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        axiom_tier="standard",
        lean_axioms=["propext", "TauCeti.PDE.existsUnique_weakMixedLame.megatheoremAx"],
        purpose="axiom_free_kernel_proof",
    )
    assert mega_ax_list.allowed is False
    assert mega_ax_list.rule_violated == "megatheorem_axiom_dependency_blocked"

    # Conditional proof requires explicit allow_megatheorems=True
    mega_no_opt = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        axiom_tier="megatheorems",
        megatheorem_count=2,
        purpose="megatheorem_conditional_proof",
        allow_megatheorems=False,
    )
    assert mega_no_opt.allowed is False
    assert mega_no_opt.rule_violated == "megatheorem_opt_in_required"

    mega_opt_in = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        axiom_tier="megatheorems",
        megatheorem_count=2,
        purpose="megatheorem_conditional_proof",
        allow_megatheorems=True,
    )
    assert mega_opt_in.allowed is True
    assert mega_opt_in.requires_megatheorem_disclosure is True

    # 3. Notes / disproof papers block axiom_free_kernel_proof and require notes_inspected=True for training
    disproof_proof = evaluate_formal_paper_governance(
        source_license="CC0-1.0",
        axiom_tier="notes",
        has_errata=True,
        is_disproof=True,
        purpose="axiom_free_kernel_proof",
    )
    assert disproof_proof.allowed is False
    assert disproof_proof.rule_violated == "errata_or_disproof_blocked_for_axiom_free_proof"
    assert disproof_proof.must_inspect_section == "## Formalization Notes"

    disproof_uninspected = evaluate_formal_paper_governance(
        source_license="CC0-1.0",
        axiom_tier="notes",
        has_errata=True,
        is_disproof=True,
        purpose="counterexample_and_obstruction_training",
        notes_inspected=False,
    )
    assert disproof_uninspected.allowed is False
    assert disproof_uninspected.rule_violated == "formalization_notes_inspection_required"

    disproof_inspected = evaluate_formal_paper_governance(
        source_license="CC0-1.0",
        axiom_tier="notes",
        has_errata=True,
        is_disproof=True,
        purpose="counterexample_and_obstruction_training",
        notes_inspected=True,
    )
    assert disproof_inspected.allowed is True
    assert disproof_inspected.axiom_regime == "DISPROOF_OR_COUNTEREXAMPLE_NOTES"
    assert disproof_inspected.must_inspect_section == "## Formalization Notes"

    # 4. Sorry and arbitrary custom axioms fail closed
    sorry_dec = evaluate_formal_paper_governance(source_license="CC-BY-4.0", has_sorry=True)
    assert sorry_dec.allowed is False
    assert sorry_dec.rule_violated == "sorry_incomplete_proof_blocked"

    custom_ax = evaluate_formal_paper_governance(
        source_license="CC-BY-4.0",
        lean_axioms=["propext", "MyUntrustedFalseAxiom"],
    )
    assert custom_ax.allowed is False
    assert custom_ax.rule_violated == "unverified_custom_axiom_blocked"


def test_cli_main_commands_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["summary", "--json"]) == 0
    out_sum = json.loads(capsys.readouterr().out)
    assert out_sum["corpus_totals"]["released_opensource_papers"] == 24_205

    assert main(["layer", "L6 Epistemic", "--json"]) == 0
    out_lay = json.loads(capsys.readouterr().out)
    assert out_lay["layer_id"] == "L6_Epistemic"

    assert main(["repo", "lab-verify", "--json"]) == 0
    out_repo = json.loads(capsys.readouterr().out)
    assert out_repo["repo_id"] == "lab-verify"
    clean_fp = next(p for p in out_repo["flagship_papers"] if p["axiom_tier"] == "standard")
    err_fp = next(p for p in out_repo["flagship_papers"] if p["has_errata"])

    assert evaluate_paper_record_governance(clean_fp, purpose="axiom_free_kernel_proof").allowed is True
    assert evaluate_paper_record_governance(err_fp, purpose="axiom_free_kernel_proof").allowed is False

    assert main(["govern", "--slug", clean_fp["slug"], "--purpose", "axiom_free_kernel_proof", "--json"]) == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["allowed"] is True

    assert main(["govern", "--axiom-tier", "megatheorems", "--megatheorem-count", "1", "--json"]) == 1
    out_blk = json.loads(capsys.readouterr().out)
    assert out_blk["allowed"] is False
    assert out_blk["rule_violated"] == "megatheorem_axiom_dependency_blocked"
