"""Content-level contamination scan for ``eval_only`` benchmarks (#40).

The URL gate in :mod:`lab_atlas.fast_guard` only sees where a row claims to
come from. This module looks at what the row says. For each ``eval_only``
entry it builds a fingerprint index from locally provided benchmark text and
scans candidate rows in three hashing tiers:

``canary``
    a known canary string (for example a benchmark GUID) appears in the row.
``exact``
    the normalized row text hashes to a benchmark item.
``ngram``
    the row shares at least one word ``ngram_n``-gram (default 13) with a
    benchmark item.
``minhash``
    the MinHash estimate of word-shingle Jaccard similarity to some benchmark
    item is at least ``minhash_threshold`` (default 0.5, 128 permutations,
    LSH banding for candidate retrieval). The default shingle is a single word
    (bag-of-words Jaccard): on the trap benchmark in
    ``scripts/bench_contamination.py`` longer shingles lost most light-edit
    traps at threshold 0.5 (see ``results/contamination_traps.json``).

A semantic tier (embedding retrieval plus a judge model) is intentionally not
part of this module: it needs model weights and is left to offline tooling.

The module is pure standard library. When numpy is installed (the ``fast``
extra), MinHash signatures are computed over the permutation axis with numpy;
the result is bit-identical to the pure-Python path. Benchmark data is never
bundled; callers pass their own local copies.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

try:  # optional: vectorized MinHash signatures
    import numpy as _np
except ImportError:  # pragma: no cover - exercised when numpy is absent
    _np = None

_MERSENNE_61 = (1 << 61) - 1
_MAX_HASH = (1 << 32) - 1
_WORD_RE = re.compile(r"[a-z0-9]+")

TIERS: tuple[str, ...] = ("canary", "exact", "ngram", "minhash")


def normalize(text: str) -> str:
    """NFKC, lowercase, keep alphanumeric word tokens separated by one space."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    return " ".join(_WORD_RE.findall(text))


def _h64(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "little")


def word_shingles(norm: str, n: int) -> set[int]:
    """Hashed word ``n``-grams of normalized text (one shingle if shorter than n)."""
    words = norm.split()
    if not words:
        return set()
    if len(words) <= n:
        return {_h64(" ".join(words))}
    return {_h64(" ".join(words[i : i + n])) for i in range(len(words) - n + 1)}


def numpy_available() -> bool:
    return _np is not None


class MinHasher:
    """Universal-hash MinHash over 64-bit shingle hashes.

    ``use_numpy=None`` uses numpy when it is installed; ``True`` requires it and
    ``False`` forces the pure-Python path. Both paths return the same signature.
    """

    def __init__(self, num_perm: int = 128, seed: int = 1, use_numpy: bool | None = None) -> None:
        if num_perm <= 0:
            raise ValueError("num_perm must be positive")
        self.num_perm = num_perm
        coeffs = []
        state = seed
        for _ in range(num_perm):
            state = _h64(f"perm:{seed}:{state}")
            a = (state % (_MERSENNE_61 - 1)) + 1
            state = _h64(f"perm-b:{seed}:{state}")
            b = state % _MERSENNE_61
            coeffs.append((a, b))
        self._coeffs = tuple(coeffs)
        if use_numpy and _np is None:
            raise ImportError("use_numpy=True needs numpy (pip install 'lab-automation-atlas[fast]')")
        self.use_numpy = _np is not None if use_numpy is None else bool(use_numpy)
        if self.use_numpy:
            a_col = _np.array([a for a, _ in coeffs], dtype=_np.uint64)[:, None]
            self._np_a_hi = a_col >> _np.uint64(32)
            self._np_a_lo = a_col & _np.uint64(0xFFFFFFFF)
            self._np_b = _np.array([b for _, b in coeffs], dtype=_np.uint64)[:, None]

    def signature(self, shingles: Iterable[int]) -> tuple[int, ...]:
        sh = list(shingles)
        if not sh:
            return (_MAX_HASH,) * self.num_perm
        if self.use_numpy:
            return self._signature_numpy(sh)
        return tuple(min(((a * x + b) % _MERSENNE_61) & _MAX_HASH for x in sh) for a, b in self._coeffs)

    def _signature_numpy(self, sh: list[int]) -> tuple[int, ...]:
        """``min((a*x + b) mod (2**61 - 1)) & 0xFFFFFFFF`` exactly, in uint64 arithmetic.

        a < 2**61 and x (reduced) < 2**61 are split into 32-bit halves so every
        partial product fits in 64 bits; carries above bit 61 fold back in
        because 2**61 is congruent to 1 modulo the Mersenne prime.
        """
        np = _np
        p = np.uint64(_MERSENNE_61)
        x = np.array(sh, dtype=np.uint64)[None, :]
        x = (x & p) + (x >> np.uint64(61))
        x = np.where(x >= p, x - p, x)
        x_hi, x_lo = x >> np.uint64(32), x & np.uint64(0xFFFFFFFF)
        hh = self._np_a_hi * x_hi  # < 2**58, weight 2**64 = 8 (mod p)
        mid = self._np_a_hi * x_lo + self._np_a_lo * x_hi  # < 2**62, weight 2**32
        ll = self._np_a_lo * x_lo  # < 2**64
        acc = (
            (hh << np.uint64(3))
            + (mid >> np.uint64(29))
            + ((mid & np.uint64((1 << 29) - 1)) << np.uint64(32))
            + (ll & p)
            + (ll >> np.uint64(61))
        )
        acc = (acc & p) + (acc >> np.uint64(61))
        acc = np.where(acc >= p, acc - p, acc) + self._np_b
        acc = np.where(acc >= p, acc - p, acc)
        return tuple(int(v) for v in (acc & np.uint64(_MAX_HASH)).min(axis=1))

    @staticmethod
    def jaccard(sig_a: Sequence[int], sig_b: Sequence[int]) -> float:
        if len(sig_a) != len(sig_b) or not sig_a:
            raise ValueError("signatures must be non-empty and equal length")
        return sum(1 for x, y in zip(sig_a, sig_b) if x == y) / len(sig_a)


@dataclass(frozen=True)
class ContentMatch:
    """A content hit: which tier fired, against which entry and item."""

    tier: str
    entry_id: str
    item_index: int
    score: float


@dataclass
class ContentIndex:
    """Fingerprint index over local copies of ``eval_only`` benchmark items."""

    ngram_n: int = 13
    minhash_shingle_n: int = 1
    num_perm: int = 128
    bands: int = 32
    minhash_threshold: float = 0.5
    seed: int = 1
    canaries: dict[str, str] = field(default_factory=dict)  # canary -> entry_id
    use_numpy: bool | None = None

    def __post_init__(self) -> None:
        if self.num_perm % self.bands:
            raise ValueError("num_perm must be divisible by bands")
        self._rows = self.num_perm // self.bands
        self._hasher = MinHasher(self.num_perm, self.seed, use_numpy=self.use_numpy)
        self._items: list[tuple[str, tuple[int, ...]]] = []  # (entry_id, signature)
        self._exact: dict[str, int] = {}
        self._ngrams: dict[int, int] = {}
        self._lsh: list[dict[tuple[int, ...], list[int]]] = [dict() for _ in range(self.bands)]

    def __len__(self) -> int:
        return len(self._items)

    def add_canary(self, canary: str, entry_id: str) -> None:
        if not canary.strip():
            raise ValueError("empty canary")
        self.canaries[canary.strip().lower()] = entry_id

    def add(self, entry_id: str, text: str) -> int:
        norm = normalize(text)
        if not norm:
            raise ValueError("benchmark item has no text")
        idx = len(self._items)
        sig = self._hasher.signature(word_shingles(norm, self.minhash_shingle_n))
        self._items.append((entry_id, sig))
        self._exact.setdefault(hashlib.sha256(norm.encode()).hexdigest(), idx)
        if len(norm.split()) >= self.ngram_n:
            for g in word_shingles(norm, self.ngram_n):
                self._ngrams.setdefault(g, idx)
        for b in range(self.bands):
            key = sig[b * self._rows : (b + 1) * self._rows]
            self._lsh[b].setdefault(key, []).append(idx)
        return idx

    def add_many(self, entry_id: str, texts: Iterable[str]) -> int:
        n = 0
        for t in texts:
            self.add(entry_id, t)
            n += 1
        return n

    def scan(self, text: str, tiers: Sequence[str] = TIERS) -> ContentMatch | None:
        """Return the first tier (in ``TIERS`` order) that matches, else ``None``."""
        unknown = set(tiers) - set(TIERS)
        if unknown:
            raise ValueError(f"unknown tiers: {sorted(unknown)}")
        raw = (text or "").lower()
        if "canary" in tiers:
            for canary, eid in self.canaries.items():
                if canary in raw:
                    return ContentMatch("canary", eid, -1, 1.0)
        norm = normalize(text)
        if not norm:
            return None
        if "exact" in tiers:
            hit = self._exact.get(hashlib.sha256(norm.encode()).hexdigest())
            if hit is not None:
                return ContentMatch("exact", self._items[hit][0], hit, 1.0)
        if "ngram" in tiers and len(norm.split()) >= self.ngram_n:
            for g in word_shingles(norm, self.ngram_n):
                hit = self._ngrams.get(g)
                if hit is not None:
                    return ContentMatch("ngram", self._items[hit][0], hit, 1.0)
        if "minhash" in tiers and self._items:
            sig = self._hasher.signature(word_shingles(norm, self.minhash_shingle_n))
            cands: set[int] = set()
            for b in range(self.bands):
                cands.update(self._lsh[b].get(sig[b * self._rows : (b + 1) * self._rows], ()))
            best, best_j = -1, 0.0
            for c in cands:
                j = MinHasher.jaccard(sig, self._items[c][1])
                if j > best_j:
                    best, best_j = c, j
            if best >= 0 and best_j >= self.minhash_threshold:
                return ContentMatch("minhash", self._items[best][0], best, best_j)
        return None


_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "resource_url",
        "spdx_license",
        "license_class",
        "commercial",
        "for_training",
        "doi",
        "arxiv_id",
        "huggingface_id",
        "parent_licenses",
        "target_platform",
        "resolve_dns",
    }
)


def _extract_strings(obj: Any, *, max_chars: int = 200_000) -> list[str]:
    """Recursively collect non-empty string leaves from nested mappings/sequences."""
    out: list[str] = []
    total = 0

    def _walk(node: Any) -> None:
        nonlocal total
        if total >= max_chars or node is None:
            return
        if isinstance(node, str):
            s = node.strip()
            if s:
                rem = max_chars - total
                chunk = s[:rem]
                out.append(chunk)
                total += len(chunk)
        elif isinstance(node, Mapping):
            for v in node.values():
                _walk(v)
        elif isinstance(node, (list, tuple)):
            for item in node:
                _walk(item)

    _walk(obj)
    return out


@dataclass(frozen=True)
class CombinedVerdict:
    """URL gate verdict plus content verdict for one training row."""

    allowed: bool
    url_allowed: bool
    url_violation: str | None
    content_match: ContentMatch | None
    content_scanned: bool = True


def audit_row_with_content(
    guard: Any,
    index: ContentIndex,
    row: Mapping[str, Any],
    *,
    text_key: str | None = None,
    text_keys: Sequence[str] | None = None,
) -> CombinedVerdict:
    """A row is allowed only when both the URL gate and the content gate pass it.

    By default, scans every non-metadata string value recursively (plus their concatenation)
    so layouts like question/answer, prompt/completion, and messages=[...] are inspected.
    When for_training is True and no text fields are present, fails closed with content_scanned=False.
    """
    verdict = guard.audit_row(row)
    for_training = bool(row.get("for_training", True))
    if not for_training:
        return CombinedVerdict(
            allowed=bool(verdict.allowed),
            url_allowed=bool(verdict.allowed),
            url_violation=verdict.policy_violation,
            content_match=None,
            content_scanned=False,
        )

    if text_keys is not None:
        keys_to_scan = list(text_keys)
        fragments: list[str] = []
        for k in keys_to_scan:
            if k in row:
                fragments.extend(_extract_strings(row[k]))
    elif text_key is not None:
        fragments = _extract_strings(row.get(text_key))
    else:
        fragments = []
        for k, v in row.items():
            if k in _METADATA_KEYS:
                continue
            fragments.extend(_extract_strings(v))

    if not fragments:
        return CombinedVerdict(
            allowed=False,
            url_allowed=bool(verdict.allowed),
            url_violation=verdict.policy_violation or "content_unscanned",
            content_match=None,
            content_scanned=False,
        )

    match: ContentMatch | None = None
    for frag in fragments:
        match = index.scan(frag)
        if match is not None:
            break
    if match is None and len(fragments) > 1:
        match = index.scan(" ".join(fragments))

    return CombinedVerdict(
        allowed=bool(verdict.allowed) and match is None,
        url_allowed=bool(verdict.allowed),
        url_violation=verdict.policy_violation,
        content_match=match,
        content_scanned=True,
    )


def eval_only_entry_ids(catalog: Mapping[str, Any]) -> list[str]:
    """Ids of catalog entries whose only allowed purpose is ``eval_only``."""
    return [e["id"] for e in catalog["entries"] if list(e.get("allowed_purposes") or []) == ["eval_only"]]
