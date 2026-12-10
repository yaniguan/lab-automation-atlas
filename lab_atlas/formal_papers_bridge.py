"""Utilization bridge and fail-closed governance for `google-deepmind/formal-papers` (`v4.36.0`).

Maps Auto-Lab's 7 architectural layers and scientific domains (`L6 Epistemic`,
`L5 Executive/Scheduling`, `L4 Twin/Verification`, `L3 Post-Training`,
`L2/L1/L0 Embodied & Robotics`, `Computational Chemistry & Materials`, and
`Quantitative Biology & Reaction Networks`) onto verified subsets of the
`24,205` open-source packages (`9,532` Auto-Lab-utilizable papers and `2,687,320`
theorems) and `84,032` `PaperLib` modules in `google-deepmind/formal-papers`.

Enforces fail-closed dual-layer license and axiom-tier governance:
1. Verifies the `Apache-2.0` formalization wrapper license together with a
   permissive underlying source paper license (`CC-BY-4.0`, `CC0-1.0`,
   `Public Domain`, or `CC-BY-3.0`) conjoined in the `lab_atlas.spdx` lattice.
2. Strictly separates `standard` Lean-axiom papers (`propext`, `Classical.choice`,
   `Quot.sound` only, `0` errata: `5,053` papers) from `megatheorems`-backed
   papers (`@[megatheorem]` private axioms: `82` papers / `3,579` library axioms,
   never silently treated as axiom-free proofs) and `notes` / `is_disproof`
   papers (`19,137` errata / `17,899` disproof papers, routed as counterexample
   and missing-hypothesis training signal gated on `## Formalization Notes`).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from lab_atlas.spdx import (
    evaluate_spdx_expression,
    is_academic_train_ok,
    is_commercial_train_ok,
    license_conj,
)

RESOURCE_DIR = Path(__file__).resolve().parent / "resources"
DEFAULT_SUMMARY_PATH = RESOURCE_DIR / "formal_papers_autolab_summary.json"

STANDARD_LEAN_AXIOMS: tuple[str, ...] = (
    "propext",
    "Classical.choice",
    "Quot.sound",
)
STANDARD_LEAN_AXIOM_SET: frozenset[str] = frozenset(STANDARD_LEAN_AXIOMS)

CANONICAL_SOURCE_LICENSE_MAP: dict[str, str] = {
    "cc by 4.0": "CC-BY-4.0",
    "cc-by-4.0": "CC-BY-4.0",
    "cc by": "CC-BY-4.0",
    "cc0 1.0": "CC0-1.0",
    "cc0-1.0": "CC0-1.0",
    "cc0": "CC0-1.0",
    "public domain": "CC0-1.0",
    "public-domain": "CC0-1.0",
    "cc by 3.0": "CC-BY-3.0",
    "cc-by-3.0": "CC-BY-3.0",
    "apache-2.0": "Apache-2.0",
    "apache 2.0": "Apache-2.0",
    "mit": "MIT",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
}

VALID_AXIOM_TIERS: frozenset[str] = frozenset({"standard", "megatheorems", "notes"})

GOVERNANCE_PURPOSES: tuple[str, ...] = (
    "axiom_free_kernel_proof",
    "megatheorem_conditional_proof",
    "counterexample_and_obstruction_training",
    "paperlib_module_import",
)

AUTOLAB_7_LAYER_IDS: tuple[str, ...] = (
    "L6_Epistemic",
    "L5_Executive_Scheduling",
    "L4_Twin_Verification",
    "L3_Post_Training",
    "L2_L1_L0_Embodied_Robotics",
    "Computational_Chemistry_Materials",
    "Quantitative_Biology_Reaction_Networks",
)

_SUMMARY_CACHE: dict[Path, tuple[int, dict[str, Any]]] = {}


@dataclass(frozen=True)
class GovernanceDecision:
    """Fail-closed license and axiom-tier governance verdict for a Formal Papers artifact."""

    allowed: bool
    status: str
    purpose: str
    rule_violated: str | None
    wrapper_spdx: str
    source_spdx: str
    effective_license_class: str
    commercial_train_ok: bool
    academic_train_ok: bool
    axiom_regime: str
    requires_megatheorem_disclosure: bool
    requires_formalization_notes_inspection: bool
    must_inspect_section: str | None
    recommended_autolab_route: str
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_formal_papers_summary(summary_path: str | Path | None = None) -> dict[str, Any]:
    """Load and cache `formal_papers_autolab_summary.json` invalidated by `(path, st_mtime_ns)`."""
    resolved = (DEFAULT_SUMMARY_PATH if summary_path is None else Path(summary_path)).resolve()
    mtime_ns = os.stat(resolved).st_mtime_ns
    cached = _SUMMARY_CACHE.get(resolved)
    if cached is not None and cached[0] == mtime_ns:
        return copy.deepcopy(cached[1])

    payload = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != "formal-papers-autolab-summary/v1":
        raise ValueError(f"Invalid formal-papers summary schema at {resolved}")
    _SUMMARY_CACHE[resolved] = (mtime_ns, payload)
    return copy.deepcopy(payload)


def get_corpus_overview(summary_path: str | Path | None = None) -> dict[str, Any]:
    """Return top-level upstream metadata, exact counts across `24,205` papers, and governance breakdown."""
    data = load_formal_papers_summary(summary_path)
    return {
        "schema_version": data["schema_version"],
        "upstream": data["upstream"],
        "corpus_totals": data["corpus_totals"],
        "governance_posture": data["governance_posture"],
    }


def _normalize_query_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")


def resolve_layer_or_domain(
    layer_query: str,
    *,
    summary_path: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve one of Auto-Lab's 7 layers/domains (by canonical ID, display name, or alias)."""
    if not isinstance(layer_query, str) or not layer_query.strip():
        raise ValueError("layer_query must be a non-empty string.")
    norm = _normalize_query_token(layer_query)
    data = load_formal_papers_summary(summary_path)
    for spec in data["autolab_7_layers_and_domains"]:
        candidates = {
            _normalize_query_token(spec["layer_id"]),
            _normalize_query_token(spec["display_name"]),
            *(_normalize_query_token(a) for a in spec.get("aliases", [])),
        }
        if norm in candidates:
            buckets = {
                b_id: data["autolab_5_domain_buckets"][b_id]
                for b_id in spec["bucket_ids"]
                if b_id in data["autolab_5_domain_buckets"]
            }
            flagships: list[dict[str, Any]] = []
            seen_slugs: set[str] = set()
            for repo_id in spec["autolab_repos"]:
                repo_info = data["autolab_repo_flagships"].get(repo_id, {})
                for fp in repo_info.get("flagship_papers", []):
                    if fp["slug"] not in seen_slugs:
                        seen_slugs.add(fp["slug"])
                        flagships.append(fp)
            result = dict(spec)
            result["matched_domain_buckets"] = buckets
            result["flagship_papers"] = flagships
            return result
    valid = ", ".join(spec["display_name"] for spec in data["autolab_7_layers_and_domains"])
    raise KeyError(f"Unknown Auto-Lab layer/domain {layer_query!r}. Valid targets: {valid}")


def list_all_layers_and_domains(summary_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return all 7 Auto-Lab layer and scientific-domain mappings."""
    data = load_formal_papers_summary(summary_path)
    return list(data["autolab_7_layers_and_domains"])


def get_repo_utilization(
    repo_id: str,
    *,
    summary_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return flagship `CC-BY-4.0`/`CC0-1.0` papers and `PaperLib` modules for an Auto-Lab repo."""
    if not isinstance(repo_id, str) or not repo_id.strip():
        raise ValueError("repo_id must be a non-empty string.")
    data = load_formal_papers_summary(summary_path)
    flagships_map: dict[str, Any] = data["autolab_repo_flagships"]
    target = repo_id.strip()
    if target not in flagships_map:
        lower_map = {k.lower(): k for k in flagships_map}
        canonical = lower_map.get(target.lower())
        if canonical is None:
            raise KeyError(f"Unknown Auto-Lab repository {repo_id!r}. Known: {sorted(flagships_map)}")
        target = canonical
    entry = dict(flagships_map[target])
    entry["repo_id"] = target
    return entry


def find_flagship_paper(
    slug_or_arxiv_id: str,
    *,
    summary_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Look up a curated flagship paper by `arxiv-YYYY.NNNNN` slug or bare arXiv ID."""
    if not isinstance(slug_or_arxiv_id, str) or not slug_or_arxiv_id.strip():
        return None
    q = slug_or_arxiv_id.strip().lower()
    data = load_formal_papers_summary(summary_path)
    for repo_info in data["autolab_repo_flagships"].values():
        for paper in repo_info.get("flagship_papers", []):
            if paper["slug"].lower() == q or paper.get("arxiv_id", "").lower() == q:
                return dict(paper)
    return None


def normalize_source_license(raw_license: str | None) -> tuple[str, bool, bool]:
    """Normalize a Formal Papers source `license_name` to SPDX.

    Returns `(spdx_expr, recognized_source_alias, is_public_domain)`.
    Unrecognized or empty strings are passed through to `evaluate_spdx_expression`
    under default-deny rules (`custom_terms`, `spdx_known=False`).
    """
    if not isinstance(raw_license, str) or not raw_license.strip():
        return "<missing>", False, False
    cleaned = re.sub(r"\s+", " ", raw_license.strip())
    low = cleaned.lower()
    is_pd = low in ("public domain", "public-domain")
    if low in CANONICAL_SOURCE_LICENSE_MAP:
        return CANONICAL_SOURCE_LICENSE_MAP[low], True, is_pd
    ev = evaluate_spdx_expression(cleaned, allow_policy_aliases=False)
    return cleaned, ev.spdx_known, False


def evaluate_formal_paper_governance(
    *,
    wrapper_license: str = "Apache-2.0",
    source_license: str | None = None,
    is_opensource: bool = True,
    axiom_tier: str = "standard",
    megatheorem_count: int = 0,
    has_errata: bool = False,
    is_disproof: bool = False,
    has_sorry: bool = False,
    lean_axioms: Sequence[str] | None = None,
    purpose: str = "axiom_free_kernel_proof",
    commercial: bool = True,
    allow_megatheorems: bool = False,
    notes_inspected: bool = False,
) -> GovernanceDecision:
    """Enforce fail-closed dual-license and 3-tier axiom/errata governance.

    Governance Invariants:
    - Both the `Apache-2.0` formalization wrapper and the underlying source work
      license (`CC-BY-4.0`, `CC0-1.0`, `Public Domain`, `CC-BY-3.0`) must be known
      and permissible for the requested `commercial` posture.
    - `@[megatheorem]`-backed packages (`axiom_tier == "megatheorems"` or
      `megatheorem_count > 0` or `*.megatheoremAx` in `lean_axioms`) are NEVER
      admitted for `axiom_free_kernel_proof`.
    - `notes` / `has_errata` / `is_disproof` packages (`19,137` / `17,899` works)
      are NEVER admitted for `axiom_free_kernel_proof` and require explicit
      `notes_inspected=True` (`## Formalization Notes`) before entering
      `counterexample_and_obstruction_training`.
    """
    if purpose not in GOVERNANCE_PURPOSES:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=str(purpose),
            rule_violated="unknown_governance_purpose",
            wrapper_spdx=str(wrapper_license),
            source_spdx=str(source_license or "<missing>"),
            effective_license_class="custom_terms",
            commercial_train_ok=False,
            academic_train_ok=False,
            axiom_regime="invalid",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_UNRECOGNIZED_PURPOSE",
            summary=f"Blocked unrecognized governance purpose {purpose!r}; must be one of {GOVERNANCE_PURPOSES}.",
        )

    # 1. Verify open-source release flag
    if is_opensource is not True:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="unreleased_or_closed_source_package",
            wrapper_spdx=str(wrapper_license),
            source_spdx=str(source_license or "<missing>"),
            effective_license_class="custom_terms",
            commercial_train_ok=False,
            academic_train_ok=False,
            axiom_regime="unverified",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_CLOSED_SOURCE",
            summary="Blocked unreleased or non-opensource work (`is_opensource != True`).",
        )

    # 2. Verify Apache-2.0 formalization wrapper license
    wrapper_str = wrapper_license.strip() if isinstance(wrapper_license, str) else ""
    wrapper_eval = evaluate_spdx_expression(wrapper_str, allow_policy_aliases=False)
    if not wrapper_eval.spdx_known or wrapper_str != "Apache-2.0":
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="wrapper_license_not_apache2",
            wrapper_spdx=wrapper_str or "<missing>",
            source_spdx=str(source_license or "<missing>"),
            effective_license_class="custom_terms",
            commercial_train_ok=False,
            academic_train_ok=False,
            axiom_regime="unverified",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_WRAPPER_LICENSE",
            summary=(
                f"Blocked formalization wrapper license {wrapper_license!r}; "
                "google-deepmind/formal-papers packages must carry verified 'Apache-2.0'."
            ),
        )

    # 3. Verify underlying source paper license (unless importing pure shared PaperLib module)
    if purpose == "paperlib_module_import" and source_license is None:
        src_spdx = "Apache-2.0"
        src_eval = wrapper_eval
    else:
        src_spdx, _, _ = normalize_source_license(source_license)
        src_eval = evaluate_spdx_expression(src_spdx, allow_policy_aliases=False)

    eff_cls = license_conj(wrapper_eval.license_class, src_eval.license_class)
    both_known = wrapper_eval.spdx_known and src_eval.spdx_known
    if not both_known:
        eff_cls = license_conj(eff_cls, "custom_terms")

    comm_ok = both_known and is_commercial_train_ok(eff_cls)
    acad_ok = both_known and is_academic_train_ok(eff_cls)

    if not both_known:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="unknown_or_missing_source_license",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=False,
            academic_train_ok=False,
            axiom_regime="unverified",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_UNKNOWN_SOURCE_LICENSE",
            summary=f"Blocked unknown or missing source paper license {source_license!r} (normalized={src_spdx!r}).",
        )

    if not acad_ok or (commercial and not comm_ok):
        violated = "academic_source_license_guard" if not acad_ok else "commercial_source_license_guard"
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated=violated,
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="unverified",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_RESTRICTIVE_SOURCE_LICENSE",
            summary=(
                f"Blocked source license {src_spdx!r} conjoined with {wrapper_str!r} "
                f"(effective_class={eff_cls!r}, commercial={commercial})."
            ),
        )

    # 4. Validate sorry-free & custom axiom hygiene
    if has_sorry is True:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="sorry_incomplete_proof_blocked",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="incomplete_sorry",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=True,
            must_inspect_section="## Formalization Notes",
            recommended_autolab_route="HALT_INCOMPLETE_PROOF",
            summary="Blocked package containing `sorry` (`has_sorry=True`).",
        )

    if not isinstance(axiom_tier, str) or axiom_tier not in VALID_AXIOM_TIERS:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="unrecognized_axiom_tier",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="invalid",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_INVALID_AXIOM_TIER",
            summary=f"Blocked unrecognized axiom_tier={axiom_tier!r}; expected one of {sorted(VALID_AXIOM_TIERS)}.",
        )

    if not isinstance(megatheorem_count, int) or isinstance(megatheorem_count, bool) or megatheorem_count < 0:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="invalid_megatheorem_count",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="invalid",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="HALT_INVALID_MEGATHEOREM_COUNT",
            summary=f"Blocked invalid megatheorem_count={megatheorem_count!r}.",
        )

    extra_axioms: list[str] = []
    mega_axioms_from_list: list[str] = []
    if lean_axioms is not None:
        for ax in lean_axioms:
            if not isinstance(ax, str) or not ax.strip():
                extra_axioms.append(repr(ax))
                continue
            ax_clean = ax.strip()
            if ax_clean in STANDARD_LEAN_AXIOM_SET:
                continue
            if "megatheorem" in ax_clean.lower():
                mega_axioms_from_list.append(ax_clean)
            else:
                extra_axioms.append(ax_clean)

    if extra_axioms:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="unverified_custom_axiom_blocked",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="untrusted_custom_axiom",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=True,
            must_inspect_section="## Formalization Notes",
            recommended_autolab_route="HALT_CUSTOM_AXIOM",
            summary=f"Blocked non-standard unverified Lean axioms {extra_axioms} outside {list(STANDARD_LEAN_AXIOMS)}.",
        )

    uses_megatheorem = (
        axiom_tier == "megatheorems"
        or megatheorem_count > 0
        or len(mega_axioms_from_list) > 0
    )
    has_notes_or_disproof = (
        axiom_tier == "notes"
        or bool(has_errata)
        or bool(is_disproof)
    )

    if not uses_megatheorem and not has_notes_or_disproof:
        axiom_regime = "STANDARD_AXIOM_FREE"
    elif uses_megatheorem and not has_notes_or_disproof:
        axiom_regime = "MEGATHEOREM_BACKED"
    elif uses_megatheorem and has_notes_or_disproof:
        axiom_regime = "MEGATHEOREM_AND_ERRATA_NOTES"
    elif is_disproof:
        axiom_regime = "DISPROOF_OR_COUNTEREXAMPLE_NOTES"
    else:
        axiom_regime = "FORMALIZATION_NOTES_WITH_ERRATA"

    must_inspect = "## Formalization Notes" if has_notes_or_disproof else None

    # 5. Enforce fail-closed purpose rules across the 3 epistemic regimes
    if purpose == "axiom_free_kernel_proof":
        if uses_megatheorem:
            return GovernanceDecision(
                allowed=False,
                status="BLOCK",
                purpose=purpose,
                rule_violated="megatheorem_axiom_dependency_blocked",
                wrapper_spdx=wrapper_str,
                source_spdx=src_spdx,
                effective_license_class=eff_cls,
                commercial_train_ok=comm_ok,
                academic_train_ok=acad_ok,
                axiom_regime=axiom_regime,
                requires_megatheorem_disclosure=True,
                requires_formalization_notes_inspection=has_notes_or_disproof,
                must_inspect_section=must_inspect,
                recommended_autolab_route="L4_CONDITIONAL_MEGATHEOREM_GATE",
                summary=(
                    "Blocked for axiom_free_kernel_proof: package depends on unproved @[megatheorem] "
                    f"private axioms (megatheorem_count={max(megatheorem_count, len(mega_axioms_from_list))}) "
                    "and must NEVER be silently treated as an axiom-free Lean proof."
                ),
            )
        if has_notes_or_disproof:
            return GovernanceDecision(
                allowed=False,
                status="BLOCK",
                purpose=purpose,
                rule_violated="errata_or_disproof_blocked_for_axiom_free_proof",
                wrapper_spdx=wrapper_str,
                source_spdx=src_spdx,
                effective_license_class=eff_cls,
                commercial_train_ok=comm_ok,
                academic_train_ok=acad_ok,
                axiom_regime=axiom_regime,
                requires_megatheorem_disclosure=False,
                requires_formalization_notes_inspection=True,
                must_inspect_section="## Formalization Notes",
                recommended_autolab_route="L3_OBSTRUCTION_AND_COUNTEREXAMPLE_POSTTRAIN",
                summary=(
                    "Blocked for axiom_free_kernel_proof: package carries formalization notes/disproofs "
                    f"(axiom_tier={axiom_tier!r}, has_errata={bool(has_errata)}, is_disproof={bool(is_disproof)}); "
                    "inspect '## Formalization Notes' and route to obstruction/counterexample training instead."
                ),
            )
        return GovernanceDecision(
            allowed=True,
            status="PASS",
            purpose=purpose,
            rule_violated=None,
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime="STANDARD_AXIOM_FREE",
            requires_megatheorem_disclosure=False,
            requires_formalization_notes_inspection=False,
            must_inspect_section=None,
            recommended_autolab_route="L4_LEAN_KERNEL_TRUSTED_PROOF",
            summary=(
                f"Approved standard axiom-free package ({wrapper_str} AND {src_spdx}, "
                "propext/Classical.choice/Quot.sound only, 0 errata)."
            ),
        )

    if purpose in ("megatheorem_conditional_proof", "paperlib_module_import"):
        if uses_megatheorem and not allow_megatheorems:
            return GovernanceDecision(
                allowed=False,
                status="BLOCK",
                purpose=purpose,
                rule_violated="megatheorem_opt_in_required",
                wrapper_spdx=wrapper_str,
                source_spdx=src_spdx,
                effective_license_class=eff_cls,
                commercial_train_ok=comm_ok,
                academic_train_ok=acad_ok,
                axiom_regime=axiom_regime,
                requires_megatheorem_disclosure=True,
                requires_formalization_notes_inspection=has_notes_or_disproof,
                must_inspect_section=must_inspect,
                recommended_autolab_route="L4_CONDITIONAL_MEGATHEOREM_GATE",
                summary=(
                    f"Blocked {purpose}: @[megatheorem] dependency detected but allow_megatheorems=False."
                ),
            )
        if has_notes_or_disproof and not notes_inspected:
            return GovernanceDecision(
                allowed=False,
                status="BLOCK",
                purpose=purpose,
                rule_violated="formalization_notes_inspection_required",
                wrapper_spdx=wrapper_str,
                source_spdx=src_spdx,
                effective_license_class=eff_cls,
                commercial_train_ok=comm_ok,
                academic_train_ok=acad_ok,
                axiom_regime=axiom_regime,
                requires_megatheorem_disclosure=uses_megatheorem,
                requires_formalization_notes_inspection=True,
                must_inspect_section="## Formalization Notes",
                recommended_autolab_route="INSPECT_FORMALIZATION_NOTES_FIRST",
                summary=(
                    f"Blocked {purpose}: errata/disproof notes present; set notes_inspected=True "
                    "after reviewing '## Formalization Notes'."
                ),
            )
        return GovernanceDecision(
            allowed=True,
            status="PASS",
            purpose=purpose,
            rule_violated=None,
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime=axiom_regime,
            requires_megatheorem_disclosure=uses_megatheorem,
            requires_formalization_notes_inspection=has_notes_or_disproof,
            must_inspect_section=must_inspect,
            recommended_autolab_route=(
                "L4_CONDITIONAL_MEGATHEOREM_PROOF" if uses_megatheorem else "L4_LEAN_KERNEL_TRUSTED_PROOF"
            ),
            summary=(
                f"Approved for {purpose} ({wrapper_str} AND {src_spdx}, regime={axiom_regime}, "
                f"megatheorem_disclosure={uses_megatheorem})."
            ),
        )

    # purpose == "counterexample_and_obstruction_training"
    if has_notes_or_disproof and not notes_inspected:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="formalization_notes_inspection_required",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime=axiom_regime,
            requires_megatheorem_disclosure=uses_megatheorem,
            requires_formalization_notes_inspection=True,
            must_inspect_section="## Formalization Notes",
            recommended_autolab_route="INSPECT_FORMALIZATION_NOTES_FIRST",
            summary=(
                "Blocked counterexample_and_obstruction_training: errata/disproof packages require "
                "explicit parsing/inspection of '## Formalization Notes' (notes_inspected=True)."
            ),
        )
    if uses_megatheorem and not allow_megatheorems:
        return GovernanceDecision(
            allowed=False,
            status="BLOCK",
            purpose=purpose,
            rule_violated="megatheorem_opt_in_required",
            wrapper_spdx=wrapper_str,
            source_spdx=src_spdx,
            effective_license_class=eff_cls,
            commercial_train_ok=comm_ok,
            academic_train_ok=acad_ok,
            axiom_regime=axiom_regime,
            requires_megatheorem_disclosure=True,
            requires_formalization_notes_inspection=has_notes_or_disproof,
            must_inspect_section=must_inspect,
            recommended_autolab_route="L4_CONDITIONAL_MEGATHEOREM_GATE",
            summary="Blocked counterexample_and_obstruction_training: @[megatheorem] package requires allow_megatheorems=True.",
        )

    return GovernanceDecision(
        allowed=True,
        status="PASS",
        purpose=purpose,
        rule_violated=None,
        wrapper_spdx=wrapper_str,
        source_spdx=src_spdx,
        effective_license_class=eff_cls,
        commercial_train_ok=comm_ok,
        academic_train_ok=acad_ok,
        axiom_regime=axiom_regime,
        requires_megatheorem_disclosure=uses_megatheorem,
        requires_formalization_notes_inspection=has_notes_or_disproof,
        must_inspect_section=must_inspect,
        recommended_autolab_route="L3_OBSTRUCTION_AND_COUNTEREXAMPLE_POSTTRAIN",
        summary=(
            f"Approved for counterexample_and_obstruction_training ({wrapper_str} AND {src_spdx}, "
            f"regime={axiom_regime}, notes_inspected={notes_inspected})."
        ),
    )


def evaluate_paper_record_governance(
    paper: dict[str, Any],
    *,
    purpose: str = "axiom_free_kernel_proof",
    commercial: bool = True,
    allow_megatheorems: bool = False,
    notes_inspected: bool = False,
) -> GovernanceDecision:
    """Evaluate fail-closed governance directly on a catalog or flagship paper dictionary."""
    raw_src = (
        paper.get("source_spdx_license")
        or paper.get("source_license_raw")
        or paper.get("license_name")
        or paper.get("source_license")
    )
    wrapper = paper.get("wrapper_spdx_license", "Apache-2.0")
    raw_open = paper.get("is_opensource", True)
    is_open = raw_open is True or raw_open == 1
    return evaluate_formal_paper_governance(
        wrapper_license=wrapper,
        source_license=raw_src,
        is_opensource=is_open,
        axiom_tier=str(paper.get("axiom_tier", "standard")),
        megatheorem_count=int(paper.get("megatheorem_count", 0) or 0),
        has_errata=bool(paper.get("has_errata", False)),
        is_disproof=bool(paper.get("is_disproof", False)),
        has_sorry=bool(paper.get("has_sorry", False)),
        lean_axioms=paper.get("lean_axioms"),
        purpose=purpose,
        commercial=commercial,
        allow_megatheorems=allow_megatheorems,
        notes_inspected=notes_inspected,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m lab_atlas.formal_papers_bridge",
        description=(
            "Bridge Auto-Lab's 7 layers/domains and 21 repositories to google-deepmind/formal-papers "
            "(v4.36.0) with fail-closed SPDX license and Lean axiom-tier governance."
        ),
    )
    parser.add_argument(
        "--summary-path",
        type=Path,
        default=None,
        help="Optional override path to formal_papers_autolab_summary.json.",
    )
    sub = parser.add_subparsers(dest="command")

    p_sum = sub.add_parser("summary", help="Show Formal Papers v4.36.0 corpus and Auto-Lab utilization overview.")
    p_sum.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    p_lay = sub.add_parser("layer", help="Inspect one of Auto-Lab's 7 layers/domains (or 'all').")
    p_lay.add_argument("target", nargs="?", default="all", help="Layer/domain ID or alias (e.g. L6, L4, chem, qbio, all).")
    p_lay.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    p_rep = sub.add_parser("repo", help="Inspect flagship CC-BY-4.0/CC0-1.0 papers and PaperLib modules for an Auto-Lab repo.")
    p_rep.add_argument("repo_id", help="Auto-Lab repository slug (e.g. lab-verify, assayfold, stepbot, WignerFlow).")
    p_rep.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    p_gov = sub.add_parser("govern", help="Run fail-closed license and axiom-tier governance check.")
    p_gov.add_argument("--slug", default=None, help="Optional curated flagship paper slug (e.g. arxiv-2512.09374).")
    p_gov.add_argument("--wrapper-license", default="Apache-2.0", help="Formalization wrapper SPDX license.")
    p_gov.add_argument("--source-license", default="CC-BY-4.0", help="Underlying source paper license.")
    p_gov.add_argument("--axiom-tier", default="standard", help="Lean axiom tier (standard, megatheorems, notes).")
    p_gov.add_argument("--megatheorem-count", type=int, default=0, help="Count of @[megatheorem] dependencies.")
    p_gov.add_argument("--has-errata", action="store_true", help="Whether per-paper formalization errata/notes exist.")
    p_gov.add_argument("--is-disproof", action="store_true", help="Whether package contains a formal counterexample/disproof.")
    p_gov.add_argument("--has-sorry", action="store_true", help="Whether package contains any `sorry`.")
    p_gov.add_argument(
        "--purpose",
        default="axiom_free_kernel_proof",
        choices=list(GOVERNANCE_PURPOSES),
        help="Intended downstream Auto-Lab usage purpose.",
    )
    p_gov.add_argument("--academic-only", action="store_true", help="Evaluate for non-commercial academic use.")
    p_gov.add_argument("--allow-megatheorems", action="store_true", help="Explicitly opt into @[megatheorem] assumptions.")
    p_gov.add_argument("--notes-inspected", action="store_true", help="Confirm '## Formalization Notes' have been parsed.")
    p_gov.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "summary"

    if cmd == "summary":
        ov = get_corpus_overview(args.summary_path)
        if getattr(args, "json", False):
            print(json.dumps(ov, indent=2))
        else:
            tot = ov["corpus_totals"]
            gov = ov["governance_posture"]
            print(
                f"google-deepmind/formal-papers ({ov['upstream']['pinned_tag']}, {ov['upstream']['wrapper_spdx_license']})\n"
                f"  Released open-source packages : {tot['released_opensource_papers']:,} across {tot['released_period_repositories']} active / {tot['defined_period_repositories']} period repos\n"
                f"  PaperLib shared modules       : {tot['paperlib_module_count']:,} ({tot['lean_declaration_count']:,} declarations, {tot['megatheorem_axiom_count']:,} @[megatheorem] axioms)\n"
                f"  Auto-Lab utilizable subset    : {tot['autolab_utilizable_papers']:,} papers / {tot['autolab_utilizable_theorems']:,} theorems\n"
                f"  Axiom tiers                   : standard={gov['axiom_tier_counts']['standard']:,}, "
                f"megatheorems={gov['axiom_tier_counts']['megatheorems']:,}, notes={gov['axiom_tier_counts']['notes']:,}\n"
                f"  Errata / disproof signal      : has_errata={gov['errata_and_disproof_counts']['has_errata_papers']:,}, "
                f"is_disproof={gov['errata_and_disproof_counts']['is_disproof_papers']:,}"
            )
        return 0

    if cmd == "layer":
        if args.target.lower() == "all":
            layers = list_all_layers_and_domains(args.summary_path)
            if args.json:
                print(json.dumps(layers, indent=2))
            else:
                for sp in layers:
                    print(
                        f"{sp['display_name']:42s} | papers={sp['paper_count']:4d} | "
                        f"theorems={sp['theorem_count']:7d} | standard={sp['standard_zero_errata_count']:3d} | "
                        f"repos={', '.join(sp['autolab_repos'])}"
                    )
            return 0
        resolved = resolve_layer_or_domain(args.target, summary_path=args.summary_path)
        if args.json:
            print(json.dumps(resolved, indent=2))
        else:
            print(f"{resolved['display_name']} ({resolved['layer_id']})")
            print(f"  Repos          : {', '.join(resolved['autolab_repos'])}")
            print(f"  Categories     : {', '.join(resolved['primary_categories'])}")
            print(f"  Papers/Theorems: {resolved['paper_count']:,} papers / {resolved['theorem_count']:,} theorems")
            print(f"  PaperLib       : {', '.join(resolved['paperlib_modules'])}")
        return 0

    if cmd == "repo":
        info = get_repo_utilization(args.repo_id, summary_path=args.summary_path)
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            print(f"{info['repo_id']} (Layer {info['layer']})")
            print(f"  PaperLib modules: {', '.join(info['recommended_paperlib_modules'])}")
            for fp in info["flagship_papers"]:
                print(
                    f"  - {fp['slug']} ({fp['primary_category']}, {fp['source_spdx_license']}, "
                    f"tier={fp['axiom_tier']}, thms={fp['theorem_count']}): {fp['title']}"
                )
        return 0

    if cmd == "govern":
        if args.slug:
            paper = find_flagship_paper(args.slug, summary_path=args.summary_path)
            if paper is None:
                print(f"Unknown flagship paper slug: {args.slug}", file=sys.stderr)
                return 1
            decision = evaluate_paper_record_governance(
                paper,
                purpose=args.purpose,
                commercial=not args.academic_only,
                allow_megatheorems=args.allow_megatheorems,
                notes_inspected=args.notes_inspected,
            )
        else:
            decision = evaluate_formal_paper_governance(
                wrapper_license=args.wrapper_license,
                source_license=args.source_license,
                axiom_tier=args.axiom_tier,
                megatheorem_count=args.megatheorem_count,
                has_errata=args.has_errata,
                is_disproof=args.is_disproof,
                has_sorry=args.has_sorry,
                purpose=args.purpose,
                commercial=not args.academic_only,
                allow_megatheorems=args.allow_megatheorems,
                notes_inspected=args.notes_inspected,
            )
        if args.json:
            print(json.dumps(decision.to_dict(), indent=2))
        else:
            print(f"[{decision.status}] {decision.summary}")
        return 0 if decision.allowed else 1

    return 1


__all__ = [
    "AUTOLAB_7_LAYER_IDS",
    "CANONICAL_SOURCE_LICENSE_MAP",
    "DEFAULT_SUMMARY_PATH",
    "GOVERNANCE_PURPOSES",
    "STANDARD_LEAN_AXIOMS",
    "STANDARD_LEAN_AXIOM_SET",
    "VALID_AXIOM_TIERS",
    "GovernanceDecision",
    "build_arg_parser",
    "evaluate_formal_paper_governance",
    "evaluate_paper_record_governance",
    "find_flagship_paper",
    "get_corpus_overview",
    "get_repo_utilization",
    "list_all_layers_and_domains",
    "load_formal_papers_summary",
    "main",
    "normalize_source_license",
    "resolve_layer_or_domain",
]


if __name__ == "__main__":
    sys.exit(main())
