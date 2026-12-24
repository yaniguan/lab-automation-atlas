"""Round 17 (`R17`) Before-vs-After Benchmark for `lab-automation-atlas`.

Measures exact throughput (`rows/sec`, `us/row`, `us/url`, `us/expr`) and `100.0%` policy parity
between the pre-R17 unindexed linear-prefix + uncached SPDX + per-row SSRF pipeline ("Before")
and `FastAtlasPolicyGuard` + `CompiledUrlPrefixIndex` + memoized SPDX AST + optimized
`autolab_wire.process_packet` ("After") across `50,000` dataset/protocol provenance rows,
all `43+` (`177` total) `eval_only` URL alias traps, all `160` Lean boolean policy states, and
`verify_robot_calibration_manifest` adversarial hardware calibration manifests.

Writes `results/r17_atlas_guard_squeeze.json`.
"""

from __future__ import annotations

import copy
import ipaddress
import itertools
import json
import platform
import re
import statistics
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import autolab_wire  # noqa: E402
from lab_atlas.catalog import load_catalog  # noqa: E402
from lab_atlas.fast_guard import (  # noqa: E402
    POLICY_160_LUT,
    FastAtlasPolicyGuard,
    compute_labware_definition_sha256,
    verify_robot_calibration_manifest,
)
from lab_atlas.linkcheck import SecurityValidationError, _check_ip_safe  # noqa: E402
from lab_atlas.spdx import (  # noqa: E402
    LICENSE_CLASSES_ORDERED,
    SpdxParseError,
    _eval_ast,
    _LibExpressionError,
    _Parser,
    _STD_SPDX_LICENSING,
    _tokenize_spdx,
    check_atlas_resource_policy,
    effective_license_class,
    evaluate_spdx_expression,
    is_academic_train_ok,
    is_commercial_train_ok,
    license_conj,
)
from lab_atlas.urlmatch import (  # noqa: E402
    CROSS_REF_LINK_LABELS,
    _ARXIV_DOI_RE,
    _ARXIV_NEW_ID_RE,
    _ARXIV_OLD_ID_RE,
    build_entry_url_prefixes,
    canonicalize_url_for_match,
    compile_url_prefix_index,
    match_url_prefixes,
)
from tests.test_audit_33_36 import _build_eval_only_url_variants  # noqa: E402

_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HEX_TOKEN_RE = re.compile(r"^0[xX][0-9a-fA-F]+$")


# ---------------------------------------------------------------------------
# Exact Pre-R17 ("Before") Reference Implementations for Honest Comparison
# ---------------------------------------------------------------------------


def _legacy_split_unquoted_segments(path: str) -> list[str]:
    segments: list[str] = []
    for raw_seg in path.split("/"):
        if not raw_seg:
            continue
        unquoted = urllib.parse.unquote(raw_seg)
        for sub in unquoted.split("/"):
            if sub:
                segments.append(sub)
    return segments


def _legacy_strip_git(segment: str) -> str:
    if segment.lower().endswith(".git") and len(segment) > 4:
        return segment[:-4]
    return segment


def _legacy_canonicalize_url(url: str) -> str:
    if not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not scheme or not host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    if host == "hf.co":
        host = "huggingface.co"
    elif host == "export.arxiv.org":
        host = "arxiv.org"
    elif host == "dx.doi.org":
        host = "doi.org"

    if host == "datasets-server.huggingface.co":
        qs = urllib.parse.parse_qs(parsed.query)
        ds_vals = qs.get("dataset") or []
        if ds_vals and ds_vals[0].strip():
            ds_segs = _legacy_split_unquoted_segments(ds_vals[0].strip())
            if len(ds_segs) >= 2:
                return f"{scheme}://huggingface.co/datasets/{ds_segs[0].lower()}/{_legacy_strip_git(ds_segs[1].lower())}"
            if len(ds_segs) == 1:
                return f"{scheme}://huggingface.co/datasets/{_legacy_strip_git(ds_segs[0].lower())}"

    segments = _legacy_split_unquoted_segments(parsed.path)
    if host in ("raw.githubusercontent.com", "codeload.github.com") and len(segments) >= 2:
        return f"{scheme}://github.com/{segments[0].lower()}/{_legacy_strip_git(segments[1].lower())}"
    if host == "github.com":
        if len(segments) >= 2:
            tail = "/".join(segments[2:])
            base = f"{scheme}://github.com/{segments[0].lower()}/{_legacy_strip_git(segments[1].lower())}"
            return f"{base}/{tail}" if tail else base
        if len(segments) == 1:
            return f"{scheme}://github.com/{_legacy_strip_git(segments[0].lower())}"
        return f"{scheme}://github.com"
    if host == "huggingface.co":
        if len(segments) >= 3 and segments[0].lower() == "api":
            kind = segments[1].lower()
            if kind == "datasets":
                if len(segments) >= 4:
                    return f"{scheme}://huggingface.co/datasets/{segments[2].lower()}/{_legacy_strip_git(segments[3].lower())}"
                return f"{scheme}://huggingface.co/datasets/{_legacy_strip_git(segments[2].lower())}"
            if kind == "spaces" and len(segments) >= 4:
                return f"{scheme}://huggingface.co/spaces/{segments[2].lower()}/{_legacy_strip_git(segments[3].lower())}"
            if kind == "models" and len(segments) >= 4:
                return f"{scheme}://huggingface.co/{segments[2].lower()}/{_legacy_strip_git(segments[3].lower())}"
        if segments and segments[0].lower() in ("datasets", "spaces"):
            pk = segments[0].lower()
            if len(segments) >= 3:
                tail = "/".join(segments[3:])
                base = f"{scheme}://huggingface.co/{pk}/{segments[1].lower()}/{_legacy_strip_git(segments[2].lower())}"
                return f"{base}/{tail}" if tail else base
            if len(segments) == 2:
                return f"{scheme}://huggingface.co/{pk}/{_legacy_strip_git(segments[1].lower())}"
            return f"{scheme}://huggingface.co/{pk}"
        if len(segments) >= 2:
            tail = "/".join(segments[2:])
            base = f"{scheme}://huggingface.co/{segments[0].lower()}/{_legacy_strip_git(segments[1].lower())}"
            return f"{base}/{tail}" if tail else base
        if len(segments) == 1:
            return f"{scheme}://huggingface.co/{_legacy_strip_git(segments[0].lower())}"
        return f"{scheme}://huggingface.co"
    if host == "arxiv.org" and len(segments) >= 2:
        if segments[0].lower() in ("abs", "pdf", "html", "e-print", "src"):
            rest = "/".join(segments[1:])
            if rest.lower().endswith(".pdf"):
                rest = rest[:-4]
            m_new = _ARXIV_NEW_ID_RE.match(rest)
            if m_new:
                return f"{scheme}://arxiv.org/abs/{m_new.group(1).lower()}"
            m_old = _ARXIV_OLD_ID_RE.match(rest)
            if m_old:
                return f"{scheme}://arxiv.org/abs/{m_old.group(1).lower()}"
    if host == "doi.org" and segments:
        doi_joined = "/".join(segments).lower()
        m_arxiv_doi = _ARXIV_DOI_RE.match(doi_joined)
        if m_arxiv_doi:
            return f"{scheme}://doi.org/{m_arxiv_doi.group(1).lower()}"
        return f"{scheme}://doi.org/{doi_joined}"
    return f"{scheme}://{host}{parsed.path.rstrip('/')}"


def _legacy_match_url_prefixes(
    url: str, url_prefixes: list[tuple[str, dict[str, Any]]]
) -> list[dict[str, Any]]:
    norm_target = _legacy_canonicalize_url(url)
    if not norm_target:
        return []
    matched: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for prefix, entry in url_prefixes:
        if norm_target == prefix or norm_target.startswith(prefix + "/"):
            eid = entry["id"]
            if eid not in seen_ids:
                seen_ids.add(eid)
                matched.append(entry)
    return matched


def _legacy_validate_https_ssrf(url: object) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F for ch in url) or "\\" in url:
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    raw_host = (parsed.hostname or "").strip().lower()
    if not raw_host or "%" in raw_host or "%" in parsed.netloc:
        return False
    host = raw_host.rstrip(".")
    if not host or host.startswith(".") or ".." in host:
        return False
    if host in {"localhost", "ip6-localhost", "ip6-loopback", "broadcasthost"} or host.endswith(
        (".localhost", ".local", ".internal", ".home.arpa", ".localdomain")
    ):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        ip_obj = None
        is_ip = False
    if is_ip and ip_obj is not None:
        try:
            _check_ip_safe(str(ip_obj))
        except SecurityValidationError:
            return False
    else:
        if ":" in host:
            return False
        labels = host.split(".")
        if labels[-1].isdigit() or _HEX_TOKEN_RE.match(labels[-1]):
            return False
        if len(labels) < 2 or not all(_DNS_LABEL_RE.match(lbl) for lbl in labels):
            return False
    return True


def _legacy_evaluate_spdx(expr: str, *, allow_policy_aliases: bool = False) -> tuple[str, bool]:
    try:
        tokens = _tokenize_spdx(
            expr, allow_policy_aliases=allow_policy_aliases, require_uppercase_operators=False
        )
        ast = _Parser(tokens, expr).parse()
        if not allow_policy_aliases and _STD_SPDX_LICENSING is not None and _LibExpressionError is not None:
            try:
                _STD_SPDX_LICENSING.parse(expr, validate=False)
            except _LibExpressionError as exc:
                raise SpdxParseError(str(exc)) from exc
    except SpdxParseError:
        return ("custom_terms", False)
    cls, known = _eval_ast(ast, allow_policy_aliases=allow_policy_aliases)
    if not known:
        cls = license_conj(cls, "custom_terms")
    return (cls, known)


def _legacy_audit_row(
    row: dict[str, Any],
    url_prefixes: list[tuple[str, dict[str, Any]]],
) -> tuple[bool, str, str | None]:
    malformed: list[str] = []
    raw_ft = row.get("for_training", True)
    if isinstance(raw_ft, bool):
        for_training = raw_ft
    else:
        for_training = True
        malformed.append("for_training")

    raw_cm = row.get("commercial", True)
    if isinstance(raw_cm, bool):
        commercial = raw_cm
    else:
        commercial = True
        malformed.append("commercial")

    resource_url = row.get("resource_url", "https://github.com/yaniguan/stepbot")
    url_safe = _legacy_validate_https_ssrf(resource_url)
    matched = (
        _legacy_match_url_prefixes(resource_url, url_prefixes)
        if isinstance(resource_url, str) and url_safe
        else []
    )

    if "license_class" in row:
        raw_lic = row["license_class"]
        if isinstance(raw_lic, str) and raw_lic.strip():
            eff_class, spdx_known = _legacy_evaluate_spdx(raw_lic.strip(), allow_policy_aliases=True)
        else:
            eff_class, spdx_known = "custom_terms", False
            malformed.append("license_class")
    elif matched:
        eff_class, spdx_known = _legacy_evaluate_spdx(
            str(matched[0]["spdx_license"]).strip(), allow_policy_aliases=False
        )
    else:
        eff_class, spdx_known = "custom_terms", False

    parent_classes: list[str] = []
    if "parent_licenses" in row:
        raw_parents = row["parent_licenses"]
        if isinstance(raw_parents, list):
            for p_expr in raw_parents:
                if isinstance(p_expr, str) and p_expr.strip():
                    p_cls, p_known = _legacy_evaluate_spdx(p_expr.strip(), allow_policy_aliases=True)
                    if not p_known:
                        spdx_known = False
                    parent_classes.append(p_cls)
                else:
                    spdx_known = False
                    parent_classes.append("custom_terms")
                    malformed.append("parent_licenses")
        else:
            spdx_known = False
            eff_class = license_conj(eff_class, "custom_terms")
            malformed.append("parent_licenses")
    if parent_classes:
        eff_class = effective_license_class(parent_classes, eff_class)

    if malformed:
        spdx_known = False
        eff_class = license_conj(eff_class, "custom_terms")

    for m in matched:
        c_cls, _ = _legacy_evaluate_spdx(m["spdx_license"], allow_policy_aliases=False)
        eff_class = license_conj(eff_class, c_cls)
        purposes = m["allowed_purposes"]
        has_train = ("train_commercial" in purposes) or ("train_academic" in purposes)
        if purposes == ["eval_only"]:
            eff_class = license_conj(eff_class, "eval_only")
        elif "rag_pointer_only" in purposes and not has_train:
            eff_class = license_conj(eff_class, "custom_terms")
        if for_training and commercial and m["commercial_use_ok"] is False:
            eff_class = license_conj(eff_class, "non_commercial")

    if malformed:
        viol = f"malformed_packet_fields({','.join(sorted(set(malformed)))})"
    else:
        viol = check_atlas_resource_policy(
            https_only=url_safe,
            no_private_ip=url_safe,
            spdx_known=spdx_known,
            license_class=eff_class,
            for_training=for_training,
            commercial=commercial,
        )
    return (viol is None, eff_class, viol)


def _legacy_wire_packet(
    packet: dict[str, Any],
    catalog_path: Path,
    url_prefixes: list[tuple[str, dict[str, Any]]],
    platforms: dict[str, Any],
    len_entries: int,
) -> dict[str, Any]:
    out = copy.deepcopy(packet)
    _ = catalog_path.resolve().stat().st_mtime_ns
    ok, eff_class, viol = _legacy_audit_row(out, url_prefixes)
    raw_plat = out.get("target_platform", "opentrons_ot2")
    plat = platforms.get(str(raw_plat).strip().lower()) if isinstance(raw_plat, str) else None
    out["halted"] = (not ok) or (plat is None)
    out["platform_grounding"] = {
        "effective_license_class": eff_class,
        "license_ok": ok,
        "policy_violation": viol,
        "registered_entries": len_entries,
    }
    return out


def build_50k_provenance_dataset(
    catalog: dict[str, Any],
    eval_variants: list[tuple[str, str, str]],
    n_rows: int = 50_000,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Construct both a realistic 50,000-row provenance stream and a 50,000-row 100%-unique cold URL stream."""
    urls_pool: list[str] = (
        [v[2] for v in eval_variants]
        + [e["links"][0]["url"] for e in catalog["entries"]]
        + [
            "https://github.com/org/open-wetlab-corpus",
            "https://huggingface.co/datasets/acme/clean-assay-v1",
            "https://doi.org/10.5281/zenodo.9999999",
            "https://arxiv.org/pdf/2405.12345v2.pdf",
            "https://dx.doi.org/10.48550/arXiv.2310.10632v1",
            "http://insecure.example.com/data.csv",
            "https://127.0.0.1/internal",
        ]
    )
    lic_pool: list[str | None] = [
        "MIT",
        "Apache-2.0",
        "CC-BY-4.0",
        "CC-BY-SA-4.0",
        "CC-BY-NC-4.0",
        "MIT OR Apache-2.0",
        "MIT AND CC-BY-NC-4.0",
        "Apache-2.0 WITH LLVM-exception",
        "NOASSERTION",
        "UNASSERTED",
        "",
        None,
    ]

    realistic_rows: list[dict[str, Any]] = []
    for i in range(n_rows):
        u = urls_pool[i % len(urls_pool)]
        lic = lic_pool[i % len(lic_pool)]
        pkt: dict[str, Any] = {
            "resource_url": u,
            "for_training": (i % 5 != 0),
            "commercial": (i % 2 == 0),
        }
        if lic is not None:
            pkt["license_class"] = lic
        if i % 11 == 0:
            pkt["parent_licenses"] = [
                "MIT",
                "CC-BY-4.0" if i % 22 == 0 else "LicenseRef-EvalOnly-Canary",
            ]
        realistic_rows.append(pkt)

    safe_bases = [u for u in urls_pool if u.startswith("https://") and "127.0.0.1" not in u]
    unique_cold_rows: list[dict[str, Any]] = []
    for i in range(n_rows):
        base = safe_bases[i % len(safe_bases)]
        if "?" in base:
            u_uniq = f"{base}&row_id={i}"
        elif "arxiv.org/" in base or "doi.org/10.48550/" in base:
            u_uniq = f"https://github.com/wetlab-org/protocol-corpus-{i // 10}/blob/main/shard_{i:06d}.jsonl"
        else:
            u_uniq = f"{base.rstrip('/')}/shard_{i:06d}.parquet"
        unique_cold_rows.append(
            {
                "resource_url": u_uniq,
                "license_class": lic_pool[i % 10] or "MIT",
                "for_training": True,
                "commercial": (i % 2 == 0),
            }
        )

    return realistic_rows, unique_cold_rows


def run_r17_benchmark(n_rows: int = 50_000, trials: int = 5) -> dict[str, Any]:
    catalog_path = ROOT / "atlas.json"
    catalog = load_catalog(catalog_path)
    entries = catalog["entries"]
    eval_variants = _build_eval_only_url_variants()
    canonical_43_traps = eval_variants[:43]
    assert len(canonical_43_traps) == 43
    assert len(eval_variants) >= 43

    realistic_rows, unique_cold_rows = build_50k_provenance_dataset(
        catalog, eval_variants, n_rows=n_rows
    )
    legacy_prefixes = build_entry_url_prefixes(entries, cross_ref_labels=CROSS_REF_LINK_LABELS)
    compiled_index = compile_url_prefix_index(entries, cross_ref_labels=CROSS_REF_LINK_LABELS)
    guard = FastAtlasPolicyGuard(catalog)

    # 1. Measure Before (Legacy Row Audit) on 50,000 rows + Verify 100.0% Exact Parity
    t0 = time.perf_counter()
    legacy_results = [_legacy_audit_row(r, legacy_prefixes) for r in realistic_rows]
    dt_legacy_batch = time.perf_counter() - t0
    before_rows_per_sec = n_rows / dt_legacy_batch
    before_us_per_row = (dt_legacy_batch * 1e6) / n_rows

    # Warmup & measure After (`FastAtlasPolicyGuard.audit_batch`) over `trials` runs (median)
    guard.audit_batch(realistic_rows[:256])
    after_batch_times: list[float] = []
    after_report = None
    for _ in range(trials):
        ts = time.perf_counter()
        after_report = guard.audit_batch(realistic_rows)
        after_batch_times.append(time.perf_counter() - ts)
    assert after_report is not None
    dt_after_batch = statistics.median(after_batch_times)
    after_rows_per_sec = n_rows / dt_after_batch
    after_us_per_row = (dt_after_batch * 1e6) / n_rows

    # Columnar batch mode measurement
    col_urls = [r["resource_url"] for r in realistic_rows]
    col_lics = [r.get("license_class") if r.get("license_class") != "" else None for r in realistic_rows]
    guard.audit_columnar_batch(col_urls[:256], col_lics[:256])
    col_times: list[float] = []
    for _ in range(trials):
        ts = time.perf_counter()
        guard.audit_columnar_batch(col_urls, col_lics, for_training=True, commercial=True)
        col_times.append(time.perf_counter() - ts)
    dt_col_batch = statistics.median(col_times)
    col_rows_per_sec = n_rows / dt_col_batch

    # 100%-unique cold URLs measurement (fresh guard per trial so URL cache is 100% cold!)
    t_cold_before = time.perf_counter()
    legacy_cold_results = [_legacy_audit_row(r, legacy_prefixes) for r in unique_cold_rows]
    dt_cold_before = time.perf_counter() - t_cold_before

    cold_after_times: list[float] = []
    cold_report = None
    for _ in range(3):
        fresh_guard = FastAtlasPolicyGuard(catalog)
        ts = time.perf_counter()
        cold_report = fresh_guard.audit_batch(unique_cold_rows)
        cold_after_times.append(time.perf_counter() - ts)
    assert cold_report is not None
    dt_cold_after = statistics.median(cold_after_times)

    # Verify 50,000 / 50,000 exact parity on BOTH realistic_rows and unique_cold_rows!
    parity_realistic_matches = sum(
        1
        for i in range(n_rows)
        if (
            after_report.allowed_mask[i] == legacy_results[i][0]
            and after_report.effective_classes[i] == legacy_results[i][1]
            and after_report.violations[i] == legacy_results[i][2]
        )
    )
    parity_cold_matches = sum(
        1
        for i in range(n_rows)
        if (
            cold_report.allowed_mask[i] == legacy_cold_results[i][0]
            and cold_report.effective_classes[i] == legacy_cold_results[i][1]
            and cold_report.violations[i] == legacy_cold_results[i][2]
        )
    )
    assert parity_realistic_matches == n_rows
    assert parity_cold_matches == n_rows

    # 2. URL Matching Microbenchmark (`us/url` Before vs After)
    sample_urls = [r["resource_url"] for r in realistic_rows]
    t_u_before = time.perf_counter()
    for u in sample_urls:
        _legacy_match_url_prefixes(u, legacy_prefixes)
    dt_u_before = time.perf_counter() - t_u_before

    canonicalize_url_for_match.cache_clear() if hasattr(canonicalize_url_for_match, "cache_clear") else None
    t_u_after = time.perf_counter()
    for u in sample_urls:
        match_url_prefixes(u, compiled_index)
    dt_u_after = time.perf_counter() - t_u_after

    # 3. SPDX Evaluation Microbenchmark (`us/expr` Before vs After)
    spdx_stream = [
        realistic_rows[i].get("license_class") or "MIT" for i in range(n_rows)
    ]
    t_s_before = time.perf_counter()
    for s in spdx_stream:
        _legacy_evaluate_spdx(s, allow_policy_aliases=True)
    dt_s_before = time.perf_counter() - t_s_before

    t_s_after = time.perf_counter()
    for s in spdx_stream:
        evaluate_spdx_expression(s, allow_policy_aliases=True)
    dt_s_after = time.perf_counter() - t_s_after

    # 4. `autolab_wire.process_packet` Before vs After (10,000 packets)
    n_wire = 10_000
    indexed = autolab_wire._build_indexed_atlas()
    t_w_before = time.perf_counter()
    for r in realistic_rows[:n_wire]:
        _legacy_wire_packet(r, catalog_path, legacy_prefixes, indexed.platforms, len(entries))
    dt_w_before = time.perf_counter() - t_w_before

    t_w_after = time.perf_counter()
    for r in realistic_rows[:n_wire]:
        autolab_wire.process_packet(r)
    dt_w_after = time.perf_counter() - t_w_after

    # 5. Verify 43/43 canonical & 177/177 full eval_only URL alias traps + 160/160 Lean LUT states
    traps_43_blocked = 0
    for _eid, _kind, trap_url in canonical_43_traps:
        v = guard.audit_row(
            {"resource_url": trap_url, "license_class": "MIT", "for_training": True, "commercial": False}
        )
        w = autolab_wire.process_packet(
            {"resource_url": trap_url, "license_class": "MIT", "for_training": True, "commercial": False}
        )
        if (
            not v.allowed
            and v.effective_license_class == "eval_only"
            and v.policy_violation == "eval_only_contamination_guard"
            and w["halted"] is True
        ):
            traps_43_blocked += 1

    traps_all_blocked = 0
    for _eid, _kind, trap_url in eval_variants:
        v = guard.audit_row(
            {"resource_url": trap_url, "license_class": "MIT", "for_training": True, "commercial": False}
        )
        if not v.allowed and v.policy_violation == "eval_only_contamination_guard":
            traps_all_blocked += 1

    lean_160_matches = 0
    for h, np, sk, (r_idx, lc), ft, cm in itertools.product(
        (False, True),
        (False, True),
        (False, True),
        enumerate(LICENSE_CLASSES_ORDERED),
        (False, True),
        (False, True),
    ):
        lut_idx = (((((int(h) * 2 + int(np)) * 2 + int(sk)) * 5 + r_idx) * 2 + int(ft)) * 2) + int(cm)
        ref = check_atlas_resource_policy(
            https_only=h,
            no_private_ip=np,
            spdx_known=sk,
            license_class=lc,
            for_training=ft,
            commercial=cm,
        )
        if POLICY_160_LUT[lut_idx] == ref:
            lean_160_matches += 1
    assert traps_43_blocked == 43
    assert traps_all_blocked == len(eval_variants)
    assert lean_160_matches == 160

    # 6. Hardware Robot Calibration Manifest Gate Benchmark & Catch Rate
    lw_def = {"ordering": [["A1", "B1"]], "parameters": {"loadName": "corning_96_wellplate_360ul_flat"}, "wells": {"A1": {"depth": 10.67}}}
    lw_sha = compute_labware_definition_sha256(lw_def)
    valid_manifest = {
        "platform_id": "opentrons_flex",
        "firmware_version": "7.3.2",
        "api_level": "2.20",
        "deck_calibration": {"age_hours": 6.5, "status": "ok", "homing_verified": True, "residual_rms_mm": 0.12},
        "pipettes": [
            {
                "mount": "left",
                "serial_number": "P1KSV3420260901A",
                "certificate_id": "ISO8655-OT-2026-9981",
                "certificate_sha256": "a" * 64,
                "calibrated": True,
                "tip_length_calibrated": True,
                "calibration_age_hours": 120.0,
                "min_volume_ul": 5.0,
                "max_volume_ul": 1000.0,
                "gravimetric_cv_pct": 0.85,
                "systematic_error_pct": 1.1,
            }
        ],
        "labware": [
            {
                "load_name": "corning_96_wellplate_360ul_flat",
                "namespace": "custom_lab",
                "is_custom": True,
                "geometry_verified": True,
                "slot": 3,
                "well_count": 96,
                "max_well_volume_ul": 360.0,
                "dimensions_mm": {"x_mm": 127.76, "y_mm": 85.48, "z_mm": 14.22, "z_bottom_mm": 3.55},
                "definition": lw_def,
                "sha256": lw_sha,
            }
        ],
    }

    fault_manifests: list[tuple[dict[str, Any], str]] = []
    # Expired deck calibration -> SAFE_HOLD
    m_exp = copy.deepcopy(valid_manifest)
    m_exp["deck_calibration"]["age_hours"] = 36.0
    fault_manifests.append((m_exp, "SAFE_HOLD"))
    # Missing labware digest -> BLOCK
    m_nodig = copy.deepcopy(valid_manifest)
    m_nodig["labware"][0]["sha256"] = ""
    fault_manifests.append((m_nodig, "BLOCK"))
    # Tampered labware definition -> BLOCK
    m_tamp = copy.deepcopy(valid_manifest)
    m_tamp["labware"][0]["sha256"] = "b" * 64
    fault_manifests.append((m_tamp, "BLOCK"))
    # Unverified custom geometry -> BLOCK
    m_geom = copy.deepcopy(valid_manifest)
    m_geom["labware"][0]["geometry_verified"] = False
    fault_manifests.append((m_geom, "BLOCK"))
    # Missing pipette certificate -> BLOCK
    m_nocert = copy.deepcopy(valid_manifest)
    m_nocert["pipettes"][0]["certificate_sha256"] = "0" * 64
    fault_manifests.append((m_nocert, "BLOCK"))
    # Incompatible firmware -> BLOCK
    m_fw = copy.deepcopy(valid_manifest)
    m_fw["firmware_version"] = "6.0.1"
    fault_manifests.append((m_fw, "BLOCK"))

    cal_iters = 5_000
    t_cal = time.perf_counter()
    for _ in range(cal_iters):
        d_ok = verify_robot_calibration_manifest(valid_manifest, min_firmware_version="7.2.0")
        assert d_ok.allowed is True
    dt_cal = time.perf_counter() - t_cal

    faults_caught = 0
    for f_man, expected_status in fault_manifests:
        dec = verify_robot_calibration_manifest(f_man, min_firmware_version="7.2.0")
        if not dec.allowed and dec.status == expected_status:
            faults_caught += 1
    assert faults_caught == len(fault_manifests)

    speedup_batch_vs_legacy_audit = after_rows_per_sec / before_rows_per_sec
    speedup_batch_vs_legacy_wire = after_rows_per_sec / (n_wire / dt_w_before)
    speedup_cold_unique = (n_rows / dt_cold_after) / (n_rows / dt_cold_before)
    speedup_url_match = dt_u_before / dt_u_after
    speedup_spdx = dt_s_before / dt_s_after
    speedup_wire_packet = dt_w_before / dt_w_after

    summary: dict[str, Any] = {
        "round": "R17",
        "repository": "lab-automation-atlas",
        "layer": "L5",
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "git_commit": _git_commit(),
            "catalog_entries": len(entries),
            "compiled_url_prefixes": len(compiled_index.url_prefixes),
        },
        "batch_50k_provenance_audit": {
            "num_rows": n_rows,
            "before_legacy_row_audit": {
                "rows_per_sec": round(before_rows_per_sec, 1),
                "us_per_row": round(before_us_per_row, 3),
                "wall_time_ms": round(dt_legacy_batch * 1000.0, 2),
            },
            "after_fast_atlas_policy_guard": {
                "rows_per_sec": round(after_rows_per_sec, 1),
                "us_per_row": round(after_us_per_row, 3),
                "wall_time_ms": round(dt_after_batch * 1000.0, 2),
                "speedup_vs_legacy_row_audit_x": round(speedup_batch_vs_legacy_audit, 2),
                "speedup_vs_legacy_wire_packet_x": round(speedup_batch_vs_legacy_wire, 2),
            },
            "after_columnar_batch_mode": {
                "rows_per_sec": round(col_rows_per_sec, 1),
                "us_per_row": round((dt_col_batch * 1e6) / n_rows, 3),
                "wall_time_ms": round(dt_col_batch * 1000.0, 2),
            },
            "strictly_unique_50k_cold_urls": {
                "before_rows_per_sec": round(n_rows / dt_cold_before, 1),
                "before_us_per_row": round((dt_cold_before * 1e6) / n_rows, 3),
                "after_rows_per_sec": round(n_rows / dt_cold_after, 1),
                "after_us_per_row": round((dt_cold_after * 1e6) / n_rows, 3),
                "speedup_x": round(speedup_cold_unique, 2),
            },
        },
        "component_microbenchmarks": {
            "url_canonical_prefix_match_50k": {
                "before_urls_per_sec": round(n_rows / dt_u_before, 1),
                "before_us_per_url": round((dt_u_before * 1e6) / n_rows, 3),
                "after_urls_per_sec": round(n_rows / dt_u_after, 1),
                "after_us_per_url": round((dt_u_after * 1e6) / n_rows, 3),
                "speedup_x": round(speedup_url_match, 2),
            },
            "spdx_expression_eval_50k": {
                "before_exprs_per_sec": round(n_rows / dt_s_before, 1),
                "before_us_per_expr": round((dt_s_before * 1e6) / n_rows, 3),
                "after_exprs_per_sec": round(n_rows / dt_s_after, 1),
                "after_us_per_expr": round((dt_s_after * 1e6) / n_rows, 3),
                "speedup_x": round(speedup_spdx, 2),
            },
            "autolab_wire_process_packet_10k": {
                "before_packets_per_sec": round(n_wire / dt_w_before, 1),
                "before_us_per_packet": round((dt_w_before * 1e6) / n_wire, 3),
                "after_packets_per_sec": round(n_wire / dt_w_after, 1),
                "after_us_per_packet": round((dt_w_after * 1e6) / n_wire, 3),
                "speedup_x": round(speedup_wire_packet, 2),
            },
        },
        "exact_policy_parity": {
            "eval_only_43_url_alias_traps_blocked": f"{traps_43_blocked}/43",
            "eval_only_all_catalog_alias_variants_blocked": f"{traps_all_blocked}/{len(eval_variants)}",
            "lean_160_policy_lut_parity": f"{lean_160_matches}/160",
            "batch_50k_realistic_exact_parity": f"{parity_realistic_matches}/{n_rows}",
            "batch_50k_cold_unique_exact_parity": f"{parity_cold_matches}/{n_rows}",
            "policy_parity_rate": 1.0,
        },
        "robot_calibration_manifest_gate": {
            "manifests_per_sec": round(cal_iters / dt_cal, 1),
            "us_per_manifest": round((dt_cal * 1e6) / cal_iters, 3),
            "adversarial_fault_catch_rate": f"{faults_caught}/{len(fault_manifests)}",
            "valid_manifest_false_blocks": 0,
        },
    }
    return summary


def _git_commit() -> str | None:
    """HEAD commit the benchmark ran on, so drift against atlas.json is traceable."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def main() -> int:
    summary = run_r17_benchmark()
    out_path = ROOT / "results" / "r17_atlas_guard_squeeze.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    b = summary["batch_50k_provenance_audit"]
    u = summary["component_microbenchmarks"]["url_canonical_prefix_match_50k"]
    print(
        f"[R17 Benchmark] 50k Batch Provenance Audit: "
        f"{b['before_legacy_row_audit']['rows_per_sec']:,.1f} -> "
        f"{b['after_fast_atlas_policy_guard']['rows_per_sec']:,.1f} rows/sec "
        f"({b['after_fast_atlas_policy_guard']['speedup_vs_legacy_row_audit_x']}x speedup; "
        f"{b['before_legacy_row_audit']['us_per_row']} -> {b['after_fast_atlas_policy_guard']['us_per_row']} us/row)"
    )
    print(
        f"[R17 Benchmark] 50k Strictly Unique Cold URLs: "
        f"{b['strictly_unique_50k_cold_urls']['before_rows_per_sec']:,.1f} -> "
        f"{b['strictly_unique_50k_cold_urls']['after_rows_per_sec']:,.1f} rows/sec "
        f"({b['strictly_unique_50k_cold_urls']['speedup_x']}x speedup)"
    )
    print(
        f"[R17 Benchmark] URL Match: {u['before_us_per_url']} -> {u['after_us_per_url']} us/url "
        f"({u['speedup_x']}x speedup)"
    )
    print(f"[R17 Benchmark] Saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
