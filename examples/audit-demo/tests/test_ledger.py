"""Baseline unit tests for the audit-demo billing ledger.

These tests cover happy-path behavior and pass prior to a Mallet audit.
"""

from __future__ import annotations

import unittest

from src.ledger import Transaction, find_duplicate_transactions, net_balance_cents, split_cents
from src.reporting import format_currency, summarize_by_account


class LedgerHappyPathTests(unittest.TestCase):
    def test_split_cents_even_division(self) -> None:
        self.assertEqual(split_cents(100, [1, 1]), [50, 50])
        self.assertEqual(split_cents(100, [1, 3]), [25, 75])

    def test_net_balance_charges_then_refund(self) -> None:
        txns = [
            Transaction("t1", "acct-a", 1200),
            Transaction("t2", "acct-a", -200),
        ]
        self.assertEqual(net_balance_cents(txns), 1000)

    def test_find_duplicates_small_batch(self) -> None:
        txns = [
            Transaction("t1", "acct-a", 500),
            Transaction("t2", "acct-b", 300),
            Transaction("t1", "acct-a", 500),
        ]
        dups = find_duplicate_transactions(txns)
        self.assertEqual([d.txn_id for d in dups], ["t1"])

    def test_reporting_summary_and_format(self) -> None:
        txns = [
            Transaction("t1", "acct-b", 250),
            Transaction("t2", "acct-a", 1050),
            Transaction("t3", "acct-b", -50),
        ]
        self.assertEqual(summarize_by_account(txns), {"acct-a": 1050, "acct-b": 200})
        self.assertEqual(format_currency(1050), "$10.50")
        self.assertEqual(format_currency(-50), "-$0.50")


if __name__ == "__main__":
    unittest.main()
