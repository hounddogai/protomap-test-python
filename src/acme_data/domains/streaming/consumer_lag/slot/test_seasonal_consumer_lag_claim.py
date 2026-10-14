"""Tests of seasonal consumer lag claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.slot.seasonal_consumer_lag_claim import (
    SeasonalConsumerLagClaim,
    SeasonalConsumerLagClaimStatus,
    build_seasonal_consumer_lag_claim_report,
    new_memory_seasonal_consumer_lag_claim_store,
    new_seasonal_consumer_lag_claim,
)
from acme_data.kit.clock import FixedClock


class SeasonalConsumerLagClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_consumer_lag_claim("code-290", "label-845")
        self.assertEqual(item.status, SeasonalConsumerLagClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_seasonal_consumer_lag_claim("code-290", "label-845")
        try:
            item.move_to(SeasonalConsumerLagClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsumerLagClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_consumer_lag_claim("code-290", "label-845")
        item.status = SeasonalConsumerLagClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsumerLagClaimStatus.REQUESTED)


class MemorySeasonalConsumerLagClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_consumer_lag_claim_store()
        item = new_seasonal_consumer_lag_claim("code-290", "label-845")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConsumerLagClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702260920)
        items: list[SeasonalConsumerLagClaim] = []
        for index in range(2):
            items.append(new_seasonal_consumer_lag_claim(f"seasonal-consumer-lag-claim-{index}", "sample"))
        report = build_seasonal_consumer_lag_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
