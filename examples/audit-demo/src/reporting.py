"""Reporting helpers for summarizing billing ledger transactions."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .ledger import Transaction


def summarize_by_account(transactions: Iterable[Transaction]) -> dict[str, int]:
    """Aggregate signed cent totals per account."""
    totals: dict[str, int] = defaultdict(int)
    for txn in transactions:
        totals[txn.account] += txn.amount_cents
    return dict(sorted(totals.items()))


def format_currency(cents: int) -> str:
    """Format an integer cent amount as a USD string."""
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}${whole}.{frac:02d}"
