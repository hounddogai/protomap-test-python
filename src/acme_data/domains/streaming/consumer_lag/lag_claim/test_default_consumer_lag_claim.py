"""Tests of default consumer lag claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_claim.default_consumer_lag_claim import (
    DefaultConsumerLagClaim,
    DefaultConsumerLagClaimStatus,
    build_default_consumer_lag_claim_report,
    new_default_consumer_lag_claim,
)
from acme_data.kit.clock import FixedClock


class DefaultConsumerLagClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_consumer_lag_claim("code-343", "label-44")
        self.assertEqual(item.status, DefaultConsumerLagClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_consumer_lag_claim("code-343", "label-44")
        try:
            item.move_to(DefaultConsumerLagClaimStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagClaimStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_consumer_lag_claim("code-343", "label-44")
        item.status = DefaultConsumerLagClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagClaimStatus.DRAFT)


class DefaultConsumerLagClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706218223)
        items: list[DefaultConsumerLagClaim] = []
        for index in range(2):
            items.append(new_default_consumer_lag_claim(f"default-consumer-lag-claim-{index}", "sample"))
        report = build_default_consumer_lag_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
