"""Core billing ledger utilities.

This module intentionally contains two subtle logic bugs and one O(n^2)
performance bottleneck for demonstrating Mallet's bug-audit and efficiency
lenses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Transaction:
    txn_id: str
    account: str
    amount_cents: int  # positive = charge, negative = credit/refund


def split_cents(total_cents: int, weights: Sequence[int]) -> list[int]:
    """Split ``total_cents`` proportionally across ``weights``.

    Intentional subtle logic bug #1:
    Uses integer truncation without distributing remainder cents, so
    ``sum(split_cents(100, [1, 1, 1])) == 99 != 100``.
    """
    if total_cents < 0:
        raise ValueError("total_cents must be non-negative")
    if not weights or any(w < 0 for w in weights):
        raise ValueError("weights must be non-empty and non-negative")
    total_weight = sum(weights)
    if total_weight == 0:
        raise ValueError("sum of weights must be positive")

    return [(total_cents * w) // total_weight for w in weights]


def net_balance_cents(transactions: Iterable[Transaction], allow_credit: bool = False) -> int:
    """Compute the net amount due in cents for a sequence of transactions.

    When ``allow_credit`` is False, the final balance due is floored at 0.

    Intentional subtle logic bug #2:
    Clamps the running balance to 0 *during* iteration instead of at the end.
    A credit (-500) followed by a charge (+1000) yields 1000 instead of 500.
    """
    balance = 0
    for txn in transactions:
        balance += txn.amount_cents
        if not allow_credit and balance < 0:
            balance = 0
    return balance


def find_duplicate_transactions(transactions: Sequence[Transaction]) -> list[Transaction]:
    """Return transactions whose ``txn_id`` appeared earlier in the sequence.

    Intentional O(n^2) performance bottleneck:
    Tracks seen IDs in a ``list`` and checks membership linearly on every item
    instead of using a ``set``.
    """
    seen: list[str] = []
    duplicates: list[Transaction] = []
    for txn in transactions:
        if txn.txn_id in seen:
            duplicates.append(txn)
        else:
            seen.append(txn.txn_id)
    return duplicates
