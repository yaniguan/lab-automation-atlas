"""Typed query helpers and 8-family taxonomy for public laboratory operation and execution logs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .catalog import load_catalog_cached
from .spdx import evaluate_spdx_expression
from .urlmatch import canonicalize_url_for_match, compile_url_prefix_index

LabLogFamily = Literal[
    "robot_runlog",
    "protocol_git_history",
    "workcell_xdl_log",
    "eln_reaction_history",
    "sdl_campaign_log",
    "synthesis_attribution_log",
    "human_manipulation_log",
    "bioprocess_telemetry_log",
]

LAB_LOG_FAMILIES: tuple[LabLogFamily, ...] = (
    "robot_runlog",
    "protocol_git_history",
    "workcell_xdl_log",
    "eln_reaction_history",
    "sdl_campaign_log",
    "synthesis_attribution_log",
    "human_manipulation_log",
    "bioprocess_telemetry_log",
)

LAB_LOG_FAMILY_DESCRIPTIONS: dict[LabLogFamily, str] = {
    "robot_runlog": "Liquid-handling robot and microplate shuttle command/execution runlogs with per-step timestamps and status.",
    "protocol_git_history": "Versioned wet-lab protocol git commit histories, step-level bugfix diffs, and procedural action graphs.",
    "workcell_xdl_log": "Modular chemical/biological workcell topologies, XDL synthesis scripts, task DAGs, and instrument event streams.",
    "eln_reaction_history": "Electronic Lab Notebook (ELN) sample/container/reaction revision histories and repository curation logs.",
    "sdl_campaign_log": "Self-Driving Lab (SDL) closed-loop optimization trajectories paired with pump/gantry/robot controller logs.",
    "synthesis_attribution_log": "Autonomous synthesis dosing/thermal/transfer execution logs paired with XRD or UV-Vis characterization spectra.",
    "human_manipulation_log": "Timestamped wet-lab human/robot manipulation action annotations and acoustic machine-event telemetry.",
    "bioprocess_telemetry_log": "Multi-batch bioreactor fermentation control-regime logs, inline Raman spectra, and long-horizon sensor drift.",
}


@dataclass(frozen=True, slots=True)
class ExcludedLogSource:
    """Explicitly blocked public repository whose upstream license is missing or unasserted."""

    slug: str
    url: str
    canonical_prefix: str
    upstream_spdx: str
    reason: str


EXCLUDED_UNLICENSED_LOG_SOURCES: dict[str, ExcludedLogSource] = {
    "opentrons-protocols": ExcludedLogSource(
        slug="opentrons-protocols",
        url="https://github.com/Opentrons/Protocols",
        canonical_prefix="https://github.com/opentrons/protocols",
        upstream_spdx="NOASSERTION",
        reason=(
            "Opentrons/Protocols has no repository LICENSE file (GitHub license API reports None / "
            "SPDX UNASSERTED); fail-closed excluded rather than mislabeling as MIT or Apache-2.0."
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class _FamilyMapping:
    primary_family: LabLogFamily
    families: tuple[LabLogFamily, ...]
    target_autolab_repos: tuple[str, ...]


# Deterministic mapping from verified atlas.json entry IDs to the 8 lab-log families.
LOG_ENTRY_TAXONOMY: dict[str, _FamilyMapping] = {
    # 1. robot_runlog
    "plateshuttle-workcell-logs": _FamilyMapping(
        primary_family="robot_runlog",
        families=("robot_runlog", "workcell_xdl_log"),
        target_autolab_repos=("stepbot", "lab-ears"),
    ),
    "opentrons-python-api-v2": _FamilyMapping(
        primary_family="robot_runlog",
        families=("robot_runlog", "protocol_git_history"),
        target_autolab_repos=("stepbot", "twinstep"),
    ),
    # 2. protocol_git_history
    "wlp": _FamilyMapping(
        primary_family="protocol_git_history",
        families=("protocol_git_history", "human_manipulation_log"),
        target_autolab_repos=("assayfold", "twinstep", "lab-hands"),
    ),
    "protocols-io": _FamilyMapping(
        primary_family="protocol_git_history",
        families=("protocol_git_history",),
        target_autolab_repos=("assayfold", "twinstep"),
    ),
    "bioprobench": _FamilyMapping(
        primary_family="protocol_git_history",
        families=("protocol_git_history",),
        target_autolab_repos=("twinstep", "assayfold"),
    ),
    # 3. workcell_xdl_log
    "chemputer-modular-xdl-logs": _FamilyMapping(
        primary_family="workcell_xdl_log",
        families=("workcell_xdl_log",),
        target_autolab_repos=("labshift", "assayfold"),
    ),
    "alabos": _FamilyMapping(
        primary_family="workcell_xdl_log",
        families=("workcell_xdl_log", "synthesis_attribution_log"),
        target_autolab_repos=("labshift", "lab-attrib"),
    ),
    "wei": _FamilyMapping(
        primary_family="workcell_xdl_log",
        families=("workcell_xdl_log",),
        target_autolab_repos=("labshift",),
    ),
    "bluesky": _FamilyMapping(
        primary_family="workcell_xdl_log",
        families=("workcell_xdl_log",),
        target_autolab_repos=("labshift", "lab-ears"),
    ),
    # 4. eln_reaction_history
    "chemotion-files-eln": _FamilyMapping(
        primary_family="eln_reaction_history",
        families=("eln_reaction_history",),
        target_autolab_repos=("lab-rehearsal", "assayfold"),
    ),
    "chemotion-repository-reactions": _FamilyMapping(
        primary_family="eln_reaction_history",
        families=("eln_reaction_history",),
        target_autolab_repos=("lab-rehearsal",),
    ),
    "open-reaction-database": _FamilyMapping(
        primary_family="eln_reaction_history",
        families=("eln_reaction_history",),
        target_autolab_repos=("lab-rehearsal", "assayfold", "buy-or-make"),
    ),
    "elabftw": _FamilyMapping(
        primary_family="eln_reaction_history",
        families=("eln_reaction_history",),
        target_autolab_repos=("lab-rehearsal",),
    ),
    # 5. sdl_campaign_log
    "sdl-thinfilm-campaign-logs": _FamilyMapping(
        primary_family="sdl_campaign_log",
        families=("sdl_campaign_log", "workcell_xdl_log"),
        target_autolab_repos=("lab-decide", "labshift", "assayfold"),
    ),
    "sdl-aunp-autonomous-logs": _FamilyMapping(
        primary_family="sdl_campaign_log",
        families=("sdl_campaign_log", "synthesis_attribution_log"),
        target_autolab_repos=("lab-decide", "lab-attrib", "assayfold"),
    ),
    "scatterlab-sdl-campaign": _FamilyMapping(
        primary_family="sdl_campaign_log",
        families=("sdl_campaign_log",),
        target_autolab_repos=("lab-decide",),
    ),
    # 6. synthesis_attribution_log
    "alab-gpss": _FamilyMapping(
        primary_family="synthesis_attribution_log",
        families=("synthesis_attribution_log", "sdl_campaign_log"),
        target_autolab_repos=("lab-attrib", "lab-decide"),
    ),
    "opxrd": _FamilyMapping(
        primary_family="synthesis_attribution_log",
        families=("synthesis_attribution_log",),
        target_autolab_repos=("lab-attrib", "assayfold"),
    ),
    # 7. human_manipulation_log
    "finebio": _FamilyMapping(
        primary_family="human_manipulation_log",
        families=("human_manipulation_log",),
        target_autolab_repos=("lab-hands", "assayfold"),
    ),
    "droid": _FamilyMapping(
        primary_family="human_manipulation_log",
        families=("human_manipulation_log",),
        target_autolab_repos=("lab-hands",),
    ),
    "dcase-task2-asd": _FamilyMapping(
        primary_family="human_manipulation_log",
        families=("human_manipulation_log",),
        target_autolab_repos=("lab-ears", "assayfold"),
    ),
    # 8. bioprocess_telemetry_log
    "indpensim-fermentation-logs": _FamilyMapping(
        primary_family="bioprocess_telemetry_log",
        families=("bioprocess_telemetry_log",),
        target_autolab_repos=("lab-feet",),
    ),
    "indpensim-bench": _FamilyMapping(
        primary_family="bioprocess_telemetry_log",
        families=("bioprocess_telemetry_log",),
        target_autolab_repos=("lab-feet",),
    ),
    "uci-gas-sensor-drift": _FamilyMapping(
        primary_family="bioprocess_telemetry_log",
        families=("bioprocess_telemetry_log",),
        target_autolab_repos=("lab-feet",),
    ),
}


@dataclass(frozen=True, slots=True)
class LabLogDatasetRecord:
    """Typed view over a public laboratory operation/execution log entry in `atlas.json`."""

    id: str
    name: str
    primary_family: LabLogFamily
    log_families: tuple[LabLogFamily, ...]
    category: str
    spdx_license: str
    license_class: str
    osi_approved: bool
    commercial_use_ok: bool
    commercial_train_ok: bool
    academic_train_ok: bool
    allowed_purposes: tuple[str, ...]
    url: str
    license_evidence: str
    doi: str | None
    protocol_formats: tuple[str, ...]
    target_autolab_repos: tuple[str, ...]
    entry: dict[str, Any]

    def __getitem__(self, key: str) -> Any:
        if hasattr(self, key):
            return getattr(self, key)
        return self.entry[key]

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain JSON-ready dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "primary_family": self.primary_family,
            "log_families": list(self.log_families),
            "category": self.category,
            "spdx_license": self.spdx_license,
            "license_class": self.license_class,
            "osi_approved": self.osi_approved,
            "commercial_use_ok": self.commercial_use_ok,
            "commercial_train_ok": self.commercial_train_ok,
            "academic_train_ok": self.academic_train_ok,
            "allowed_purposes": list(self.allowed_purposes),
            "url": self.url,
            "license_evidence": self.license_evidence,
            "doi": self.doi,
            "protocol_formats": list(self.protocol_formats),
            "target_autolab_repos": list(self.target_autolab_repos),
        }


def is_excluded_unlicensed_log_source(url_or_slug: str) -> tuple[bool, ExcludedLogSource | None]:
    """Return `(True, ExcludedLogSource)` if `url_or_slug` matches a fail-closed unlicensed repo."""
    if not isinstance(url_or_slug, str) or not url_or_slug.strip():
        return False, None
    token = url_or_slug.strip().lower()
    if token in EXCLUDED_UNLICENSED_LOG_SOURCES:
        return True, EXCLUDED_UNLICENSED_LOG_SOURCES[token]
    if token in ("opentrons/protocols", "github.com/opentrons/protocols"):
        return True, EXCLUDED_UNLICENSED_LOG_SOURCES["opentrons-protocols"]
    canon = canonicalize_url_for_match(url_or_slug)
    for exc in EXCLUDED_UNLICENSED_LOG_SOURCES.values():
        if canon == exc.canonical_prefix or canon.startswith(exc.canonical_prefix + "/"):
            return True, exc
    return False, None


def check_log_source_admissibility(
    url_or_id: str,
    *,
    commercial_only: bool = True,
    for_training: bool = True,
    catalog: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Fail-closed admissibility check for a lab-log source URL or `atlas.json` entry ID."""
    excluded, exc_info = is_excluded_unlicensed_log_source(url_or_id)
    if excluded and exc_info is not None:
        return False, f"BLOCKED_UNLICENSED_SOURCE ({exc_info.upstream_spdx}): {exc_info.reason}"

    cat = catalog if catalog is not None else load_catalog_cached()
    by_id = {e["id"]: e for e in cat["entries"]}
    matched_entries: list[dict[str, Any]] = []
    if url_or_id in by_id:
        matched_entries.append(by_id[url_or_id])
    else:
        idx = compile_url_prefix_index(cat["entries"])
        matched_entries.extend(idx.match_url(url_or_id))

    if not matched_entries:
        return False, f"BLOCKED_UNREGISTERED_SOURCE: {url_or_id!r} is not registered in atlas.json."

    for entry in matched_entries:
        ev = evaluate_spdx_expression(entry["spdx_license"])
        if not ev.spdx_known:
            return False, f"BLOCKED_UNKNOWN_SPDX: {entry['id']} ({entry['spdx_license']})"
        if for_training and entry["allowed_purposes"] == ["eval_only"]:
            return False, f"BLOCKED_EVAL_ONLY_BENCHMARK: {entry['id']} is restricted to eval_only."
        if commercial_only:
            if not entry["commercial_use_ok"] or not ev.commercial_train_ok:
                return (
                    False,
                    f"BLOCKED_NON_COMMERCIAL_OR_COPYLEFT: {entry['id']} ({entry['spdx_license']}, class={ev.license_class}).",
                )
        elif for_training and not ev.academic_train_ok:
            return (
                False,
                f"BLOCKED_NON_TRAINABLE_LICENSE: {entry['id']} ({entry['spdx_license']}, class={ev.license_class}).",
            )
    return True, "ok"


def list_lab_log_datasets(
    *,
    log_family: str | None = None,
    commercial_only: bool = False,
    primary_only: bool = False,
    include_eval_only: bool = True,
    include_software: bool = True,
    catalog: dict[str, Any] | None = None,
) -> list[LabLogDatasetRecord]:
    """Return typed lab-log entries classified across the 8 Auto-Lab operation-log families.

    Parameters
    ----------
    log_family:
        Optional family slug in `LAB_LOG_FAMILIES` (`robot_runlog`, `protocol_git_history`,
        `workcell_xdl_log`, `eln_reaction_history`, `sdl_campaign_log`,
        `synthesis_attribution_log`, `human_manipulation_log`, `bioprocess_telemetry_log`).
    commercial_only:
        When True, strictly retain entries with `commercial_use_ok=True`, permissive SPDX
        `commercial_train_ok=True` (blocking `CC-BY-SA-4.0`, `AGPL-3.0-only`, `CC-BY-NC-*`,
        and `LicenseRef-FineBio-NonCommercial`), and exclude `eval_only`-restricted benchmarks.
    primary_only:
        When True and `log_family` is specified, match only `primary_family == log_family`.
    include_eval_only:
        When False, exclude held-out `eval_only` entries even when `commercial_only=False`.
    include_software:
        When False, exclude `category == "software"` engines (`alabos`, `bluesky`, `wei`, etc.).
    """
    if log_family is not None and log_family not in LAB_LOG_FAMILIES:
        raise ValueError(
            f"Unknown log_family {log_family!r}; expected one of {LAB_LOG_FAMILIES}."
        )

    cat = catalog if catalog is not None else load_catalog_cached()
    by_id = {e["id"]: e for e in cat["entries"]}

    results: list[LabLogDatasetRecord] = []
    for entry_id, mapping in LOG_ENTRY_TAXONOMY.items():
        entry = by_id.get(entry_id)
        if entry is None:
            continue
        if not include_software and entry["category"] == "software":
            continue
        if log_family is not None:
            if primary_only and mapping.primary_family != log_family:
                continue
            if not primary_only and log_family not in mapping.families:
                continue

        is_eval_only = entry["allowed_purposes"] == ["eval_only"]
        if not include_eval_only and is_eval_only:
            continue

        ev = evaluate_spdx_expression(entry["spdx_license"])
        if commercial_only:
            if is_eval_only or not entry["commercial_use_ok"] or not ev.commercial_train_ok:
                continue

        results.append(
            LabLogDatasetRecord(
                id=entry["id"],
                name=entry["name"],
                primary_family=mapping.primary_family,
                log_families=mapping.families,
                category=entry["category"],
                spdx_license=entry["spdx_license"],
                license_class=ev.license_class,
                osi_approved=entry["osi_approved"],
                commercial_use_ok=entry["commercial_use_ok"],
                commercial_train_ok=ev.commercial_train_ok,
                academic_train_ok=ev.academic_train_ok,
                allowed_purposes=tuple(entry["allowed_purposes"]),
                url=entry["links"][0]["url"],
                license_evidence=entry["license_evidence"],
                doi=entry["doi"],
                protocol_formats=tuple(entry["protocol_formats"]),
                target_autolab_repos=mapping.target_autolab_repos,
                entry=entry,
            )
        )
    return results


def summarize_lab_log_families(
    *,
    commercial_only: bool = False,
    primary_only: bool = False,
    catalog: dict[str, Any] | None = None,
) -> dict[LabLogFamily, list[str]]:
    """Return ordered `{log_family: [entry_id, ...]}` across all 8 lab-log families."""
    cat = catalog if catalog is not None else load_catalog_cached()
    return {
        fam: [
            rec.id
            for rec in list_lab_log_datasets(
                log_family=fam,
                commercial_only=commercial_only,
                primary_only=primary_only,
                catalog=cat,
            )
        ]
        for fam in LAB_LOG_FAMILIES
    }
