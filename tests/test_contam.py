import random

import pytest

from lab_atlas.catalog import load_catalog
from lab_atlas.contam import (
    ContentIndex,
    MinHasher,
    audit_row_with_content,
    eval_only_entry_ids,
    normalize,
    word_shingles,
)
from lab_atlas.fast_guard import FastAtlasPolicyGuard

ITEM = (
    "Which reagent volume should be transferred to well B3 after the second "
    "incubation step when the plate map lists a 1:4 dilution of the stock? "
    "A. 25 uL B. 50 uL C. 75 uL D. 100 uL"
)
UNRELATED = (
    "The robot arm moved the plate from the hotel to the reader and logged the "
    "barcode, then returned to its home position before the next scheduled run."
)


@pytest.fixture()
def index():
    idx = ContentIndex()
    idx.add("lab-bench", ITEM)
    idx.add_canary("canary-guid-1234", "lab-bench")
    return idx


def test_normalize_is_case_and_whitespace_invariant():
    assert normalize("  Hello,\n  WORLD!! ") == "hello world"
    assert normalize(ITEM.upper()) == normalize(ITEM)


def test_exact_tier_catches_reformatted_copy(index):
    m = index.scan("\n".join(ITEM.upper().split()))
    assert m is not None and m.tier == "exact" and m.entry_id == "lab-bench"


def test_canary_tier(index):
    m = index.scan("some row that embeds CANARY-GUID-1234 somewhere")
    assert m is not None and m.tier == "canary"


def test_ngram_tier_catches_partial_copy(index):
    words = ITEM.split()
    partial = "prefix text " + " ".join(words[:20]) + " suffix text"
    m = index.scan(partial)
    assert m is not None and m.tier == "ngram"


def test_minhash_tier_catches_light_edit(index):
    rng = random.Random(0)
    words = ITEM.split()
    for i in rng.sample(range(len(words)), 6):  # ~14% substitutions
        words[i] = "zzz"
    edited = " ".join(words)
    m = index.scan(edited)
    assert m is not None and m.tier in ("ngram", "minhash")
    m2 = index.scan(edited, ("minhash",))
    assert m2 is not None and m2.score >= 0.5


def test_unrelated_text_passes(index):
    assert index.scan(UNRELATED) is None
    assert index.scan("") is None


def test_unknown_tier_rejected(index):
    with pytest.raises(ValueError):
        index.scan(ITEM, ("semantic",))


def test_minhash_estimates_jaccard():
    h = MinHasher(256, seed=3)
    a = set(range(100))
    b = set(range(50, 150))  # true Jaccard = 50/150
    est = MinHasher.jaccard(h.signature(a), h.signature(b))
    assert abs(est - 1 / 3) < 0.1
    assert MinHasher.jaccard(h.signature(a), h.signature(a)) == 1.0


def test_word_shingles_short_text_is_single_shingle():
    assert len(word_shingles("a b c", 13)) == 1
    assert word_shingles("", 3) == set()


def test_combined_gate_blocks_copied_item_under_unknown_url(index):
    guard = FastAtlasPolicyGuard()
    row = {
        "resource_url": "https://example.org/mirror/data.jsonl",
        "spdx_license": "CC-BY-4.0",
        "for_training": True,
        "text": ITEM,
    }
    v = audit_row_with_content(guard, index, row)
    assert v.url_allowed is True
    assert v.allowed is False and v.content_match.tier == "exact"
    clean = dict(row, text=UNRELATED)
    assert audit_row_with_content(guard, index, clean).allowed is True


def test_combined_gate_keeps_url_block(index):
    guard = FastAtlasPolicyGuard()
    row = {
        "resource_url": "https://huggingface.co/datasets/futurehouse/lab-bench",
        "spdx_license": "CC-BY-4.0",
        "for_training": True,
        "text": UNRELATED,
    }
    v = audit_row_with_content(guard, index, row)
    assert v.allowed is False and v.url_allowed is False and v.content_match is None


def test_eval_only_entry_ids_cover_known_benchmarks():
    ids = eval_only_entry_ids(load_catalog())
    for eid in ("lab-bench", "bioprobench", "bixbench", "chembench"):
        assert eid in ids


def test_content_gate_scans_non_text_layouts_and_fails_closed_when_unscanned(index):
    """Issue #45: question, messages, prompt+completion are scanned; missing text fails closed."""
    guard = FastAtlasPolicyGuard()
    base = {"resource_url": "https://example.org/m.jsonl", "spdx_license": "CC-BY-4.0", "for_training": True, "commercial": True}

    v_q = audit_row_with_content(guard, index, {**base, "question": ITEM})
    assert v_q.allowed is False and v_q.content_match is not None and v_q.content_scanned is True

    v_msg = audit_row_with_content(guard, index, {**base, "messages": [{"role": "user", "content": ITEM}]})
    assert v_msg.allowed is False and v_msg.content_match is not None and v_msg.content_scanned is True

    words = ITEM.split()
    v_split = audit_row_with_content(
        guard,
        index,
        {**base, "prompt": " ".join(words[:15]), "completion": " ".join(words[15:])},
    )
    assert v_split.allowed is False and v_split.content_match is not None and v_split.content_scanned is True

    v_empty = audit_row_with_content(guard, index, dict(base))
    assert v_empty.allowed is False and v_empty.content_scanned is False


def test_excluded_unlicensed_opentrons_protocols_blocked_even_when_claiming_mit():
    """Issue #44: excluded Opentrons/Protocols URLs must be blocked even when packet asserts MIT/Apache-2.0."""
    import autolab_wire

    guard = FastAtlasPolicyGuard()
    urls = [
        "https://github.com/Opentrons/Protocols",
        "https://github.com/Opentrons/Protocols/tree/master/protoBuilds",
        "https://raw.githubusercontent.com/Opentrons/Protocols/master/README.md",
    ]
    for url in urls:
        for lic in ("MIT", "Apache-2.0"):
            row = {"resource_url": url, "license_class": lic, "commercial": True, "for_training": True}
            assert guard.audit_row(row).allowed is False, f"audit_row admitted {url} ({lic})"
            pkt = autolab_wire.process_packet(dict(row))
            assert pkt["halted"] is True, f"process_packet admitted {url} ({lic})"


def test_real_contamination_receipt_meets_success_rule() -> None:
    import json
    from pathlib import Path

    receipt = json.loads((Path(__file__).resolve().parents[1] / "results" / "contamination_real.json").read_text())
    assert receipt["data"] == "local_jsonl"
    assert receipt["benchmark_items"] == 4441
    assert receipt["clean_rows"] == 4595
    default = receipt["results"]["exact+ngram13+minhash"]
    assert default["recall_light_edit"] >= 0.95
    assert default["false_positive_rate"] <= 0.005
    assert "n=1,t=0.5" in receipt["criteria"]["gate_success_points"]
    assert receipt["default_config_flagged_clean_rows"]["count"] == default["false_positives"]
