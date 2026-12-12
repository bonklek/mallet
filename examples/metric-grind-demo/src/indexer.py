"""Unoptimized multi-term text search kernel (baseline).

Given a list of document strings and a batch of multi-term queries, return for
each query the sorted list of document indices that contain ALL query terms
(case-insensitive ASCII word tokens).

Baseline complexity: O(|queries| * |docs| * |tokens_per_doc|) because every
document is re-tokenized on every query with linear membership scans.
"""

from __future__ import annotations

import re
from typing import Sequence

_WORD_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric tokens from ``text``."""
    return _WORD_RE.findall(text.lower())


def search_corpus(docs: Sequence[str], queries: Sequence[Sequence[str]]) -> list[list[int]]:
    """Return sorted matching document indices for each multi-term AND query."""
    results: list[list[int]] = []
    for query in queries:
        norm_terms = [t.lower() for t in query]
        matched: list[int] = []
        for doc_id, doc in enumerate(docs):
            tokens = tokenize(doc)
            all_present = True
            for term in norm_terms:
                if term not in tokens:
                    all_present = False
                    break
            if all_present:
                matched.append(doc_id)
        results.append(matched)
    return results
