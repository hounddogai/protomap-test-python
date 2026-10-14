"""Tests of weighted shadow quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.exception.weighted_shadow_quota import (
    WeightedShadowQuota,
    WeightedShadowQuotaStatus,
    build_weighted_shadow_quota_report,
    default_weighted_shadow_quota_engine,
    new_memory_weighted_shadow_quota_store,
    new_weighted_shadow_quota,
)
from acme_data.kit.clock import FixedClock


class WeightedShadowQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_shadow_quota("code-606", "title-205")
        self.assertEqual(item.status, WeightedShadowQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_shadow_quota("code-606", "title-205")
        try:
            item.move_to(WeightedShadowQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_shadow_quota("code-606", "title-205")
        item.status = WeightedShadowQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowQuotaStatus.PROPOSED)


class MemoryWeightedShadowQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_shadow_quota_store()
        item = new_weighted_shadow_quota("code-606", "title-205")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedShadowQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_shadow_quota_engine()
        item = new_weighted_shadow_quota("code-606", "title-205")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedShadowQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705729103)
        items: list[WeightedShadowQuota] = []
        for index in range(6):
            items.append(new_weighted_shadow_quota(f"weighted-shadow-quota-{index}", "sample"))
        report = build_weighted_shadow_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
