"""Croissant 1.0 JSON-LD export of dataset governance posture (#41).

Each ``dataset`` entry in ``atlas.json`` is rendered as a minimal Croissant
record that carries its name, landing URL, SPDX license, citation, the
``allowed_purposes`` list, the ``eval_only`` flag and the contamination
warning. No ``distribution`` is emitted: the atlas is a pointer registry and
never fabricates file checksums.

Governance fields live in the ``atlas:`` namespace so that standard Croissant
readers ignore them, while the human-readable posture is also mirrored into the
Croissant RAI ``rai:dataUseCases`` and ``rai:dataLimitations`` fields.

The module is dependency-free. Validation with ``mlcroissant`` is optional and
lives in ``scripts/export_croissant.py``.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

CROISSANT_CONFORMS_TO = "http://mlcommons.org/croissant/1.0"
ATLAS_NAMESPACE = "https://github.com/yaniguan/lab-automation-atlas/ns#"

# Official Croissant 1.0 context (from mlcommons/croissant datasets/1.0),
# extended with the RAI prefix and the atlas governance namespace.
CROISSANT_CONTEXT: dict[str, Any] = {
    "@language": "en",
    "@vocab": "https://schema.org/",
    "atlas": ATLAS_NAMESPACE,
    "citeAs": "cr:citeAs",
    "column": "cr:column",
    "conformsTo": "dct:conformsTo",
    "cr": "http://mlcommons.org/croissant/",
    "rai": "http://mlcommons.org/croissant/RAI/",
    "data": {"@id": "cr:data", "@type": "@json"},
    "dataType": {"@id": "cr:dataType", "@type": "@vocab"},
    "dct": "http://purl.org/dc/terms/",
    "equivalentProperty": "cr:equivalentProperty",
    "examples": {"@id": "cr:examples", "@type": "@json"},
    "extract": "cr:extract",
    "field": "cr:field",
    "fileProperty": "cr:fileProperty",
    "fileObject": "cr:fileObject",
    "fileSet": "cr:fileSet",
    "format": "cr:format",
    "includes": "cr:includes",
    "isLiveDataset": "cr:isLiveDataset",
    "jsonPath": "cr:jsonPath",
    "key": "cr:key",
    "md5": "cr:md5",
    "parentField": "cr:parentField",
    "path": "cr:path",
    "recordSet": "cr:recordSet",
    "references": "cr:references",
    "regex": "cr:regex",
    "repeated": "cr:repeated",
    "replace": "cr:replace",
    "samplingRate": "cr:samplingRate",
    "sc": "https://schema.org/",
    "separator": "cr:separator",
    "source": "cr:source",
    "subField": "cr:subField",
    "transform": "cr:transform",
}

# Keys every exported record must carry (Croissant required metadata plus the
# atlas governance fields this export exists for).
REQUIRED_KEYS: tuple[str, ...] = (
    "@context",
    "@type",
    "conformsTo",
    "name",
    "description",
    "url",
    "license",
    "atlas:allowedPurposes",
    "atlas:evalOnly",
)

_SPDX_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-+]*$")
_LINK_PREFERENCE = ("HF", "site", "GitHub", "paper", "Zenodo", "data", "docs")


def spdx_to_license_url(spdx: str, license_evidence: str | None = None) -> str | None:
    """Map an SPDX expression to a Croissant ``license`` URL.

    * A single SPDX id maps to its canonical ``https://spdx.org/licenses/<id>.html``.
    * ``LicenseRef-*``, ``NOASSERTION`` and compound expressions cannot be
      expressed as one SPDX URL, so they fall back to the entry's
      ``license_evidence`` page (``None`` if there is none).
    """
    raw = (spdx or "").strip()
    if (
        raw
        and raw != "NOASSERTION"
        and not raw.startswith("LicenseRef-")
        and " " not in raw
        and _SPDX_ID_RE.match(raw)
    ):
        return f"https://spdx.org/licenses/{raw}.html"
    return license_evidence or None


def _primary_url(entry: Mapping[str, Any]) -> str | None:
    hf = entry.get("huggingface_id")
    if hf:
        return f"https://huggingface.co/datasets/{hf}"
    links = entry.get("links") or []
    by_label = {str(link.get("label")): link.get("url") for link in links}
    for label in _LINK_PREFERENCE:
        if by_label.get(label):
            return by_label[label]
    return links[0]["url"] if links else None


def entry_to_croissant(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Render one atlas dataset entry as a Croissant 1.0 JSON-LD record."""
    if entry.get("category") != "dataset":
        raise ValueError(f"entry {entry.get('id')!r} is not a dataset entry")
    purposes = list(entry.get("allowed_purposes") or [])
    eval_only = purposes == ["eval_only"]
    spdx = str(entry.get("spdx_license") or "")
    record: dict[str, Any] = {
        "@context": CROISSANT_CONTEXT,
        "@type": "sc:Dataset",
        "@id": f"{ATLAS_NAMESPACE}{entry['id']}",
        "conformsTo": CROISSANT_CONFORMS_TO,
        "name": entry["name"],
        "description": entry.get("role") or entry["name"],
        "url": _primary_url(entry),
        "license": spdx_to_license_url(spdx, entry.get("license_evidence")),
        "sameAs": [link["url"] for link in entry.get("links") or []],
        "atlas:id": entry["id"],
        "atlas:spdxLicense": spdx,
        "atlas:licenseEvidence": entry.get("license_evidence"),
        "atlas:commercialUseOk": entry.get("commercial_use_ok"),
        "atlas:allowedPurposes": purposes,
        "atlas:evalOnly": eval_only,
        "atlas:contaminationWarning": entry.get("contamination_warning"),
        "atlas:lastChecked": entry.get("last_checked"),
        "rai:dataUseCases": "Allowed purposes: " + (", ".join(purposes) if purposes else "none"),
    }
    if entry.get("doi"):
        record["citeAs"] = f"https://doi.org/{entry['doi']}"
    limitations = []
    if eval_only:
        limitations.append("Evaluation only: do not use for training or tuning.")
    if entry.get("contamination_warning"):
        limitations.append(str(entry["contamination_warning"]))
    if limitations:
        record["rai:dataLimitations"] = " ".join(limitations)
    if entry.get("huggingface_id"):
        record["atlas:huggingfaceId"] = entry["huggingface_id"]
    return record


def export_croissant(catalog: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Export every dataset entry of a loaded catalog, in catalog order."""
    return [entry_to_croissant(e) for e in catalog["entries"] if e.get("category") == "dataset"]


def structural_errors(record: Mapping[str, Any]) -> list[str]:
    """Zero-dependency structural check of an exported record.

    This is not a replacement for the ``mlcroissant`` validator; it guards the
    invariants of this exporter (required keys present and non-empty, no
    fabricated ``distribution``, governance flag consistent with purposes).
    """
    errors: list[str] = []
    for key in REQUIRED_KEYS:
        if key not in record or record[key] in (None, "", []):
            if key == "atlas:evalOnly" and record.get(key) is False:
                continue
            errors.append(f"missing or empty {key}")
    if record.get("conformsTo") != CROISSANT_CONFORMS_TO:
        errors.append("conformsTo is not Croissant 1.0")
    if "distribution" in record:
        errors.append("distribution must not be emitted (no fabricated checksums)")
    purposes = record.get("atlas:allowedPurposes") or []
    if bool(record.get("atlas:evalOnly")) != (list(purposes) == ["eval_only"]):
        errors.append("atlas:evalOnly disagrees with atlas:allowedPurposes")
    return errors


def upstream_license_ids(upstream: Mapping[str, Any]) -> list[str]:
    """Extract normalized license identifiers from an upstream Croissant record.

    Hugging Face publishes ``license`` as a string or list of strings: a
    ``https://choosealicense.com/licenses/<id>/`` URL, an SPDX URL, a bare id
    (``cc-by-4.0``) or a free-form URL. Returned ids are lowercase with those
    URL prefixes and any ``.html`` or trailing ``/`` suffix removed.
    """
    raw = upstream.get("license")
    if raw is None:
        raw = upstream.get("sc:license")
    items = raw if isinstance(raw, list) else [raw]
    out: list[str] = []
    for item in items:
        if isinstance(item, Mapping):
            item = item.get("@id") or item.get("url") or item.get("name")
        if not item:
            continue
        text = str(item).strip()
        text = re.sub(r"^https?://spdx\.org/licenses/", "", text, flags=re.I)
        text = re.sub(r"^https?://choosealicense\.com/licenses/", "", text, flags=re.I)
        text = re.sub(r"(\.html?)?/?$", "", text, flags=re.I)
        out.append(text.lower())
    return out


def compare_license(atlas_spdx: str, upstream: Mapping[str, Any] | None) -> str:
    """Classify an atlas SPDX value against an upstream Croissant record.

    Returns ``"missing"`` (no upstream record or no license in it), ``"agree"``
    (every SPDX id in the atlas expression appears upstream) or ``"disagree"``.
    """
    if upstream is None:
        return "missing"
    ups = upstream_license_ids(upstream)
    if not ups:
        return "missing"
    ids = [tok.lower() for tok in re.split(r"\s+(?:AND|OR|WITH)\s+|[()]", atlas_spdx or "") if tok.strip()]
    if not ids:
        return "disagree"
    return "agree" if all(i in ups for i in ids) else "disagree"
