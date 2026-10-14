"""Tests of legacy consumer lag ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.policy.legacy_consumer_lag_ledger import (
    LegacyConsumerLagLedgerStatus,
    new_legacy_consumer_lag_ledger,
)


class LegacyConsumerLagLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_consumer_lag_ledger("code-570", "name-802")
        self.assertEqual(item.status, LegacyConsumerLagLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_consumer_lag_ledger("code-570", "name-802")
        try:
            item.move_to(LegacyConsumerLagLedgerStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsumerLagLedgerStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_consumer_lag_ledger("code-570", "name-802")
        item.status = LegacyConsumerLagLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsumerLagLedgerStatus.REQUESTED)
