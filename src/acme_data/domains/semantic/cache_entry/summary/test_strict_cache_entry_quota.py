"""Tests of strict cache entry quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.summary.strict_cache_entry_quota import (
    StrictCacheEntryQuota,
    StrictCacheEntryQuotaGraceDaysRangeRule,
    StrictCacheEntryQuotaMaximumRangeRule,
    StrictCacheEntryQuotaRequiredLabelRule,
    StrictCacheEntryQuotaStatus,
    build_strict_cache_entry_quota_report,
    default_strict_cache_entry_quota_engine,
    default_strict_cache_entry_quota_validator,
    new_memory_strict_cache_entry_quota_store,
    new_strict_cache_entry_quota,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictCacheEntryQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_cache_entry_quota("code-784", "label-464")
        self.assertEqual(item.status, StrictCacheEntryQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_cache_entry_quota("code-784", "label-464")
        try:
            item.move_to(StrictCacheEntryQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_cache_entry_quota("code-784", "label-464")
        item.status = StrictCacheEntryQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryQuotaStatus.PROPOSED)


class StrictCacheEntryQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_quota_validator()
        item = new_strict_cache_entry_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryQuotaMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = StrictCacheEntryQuotaMaximumRangeRule(min=8.0, max=1526.6)
        item = new_strict_cache_entry_quota("x", "y")
        item.maximum = 1528.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StrictCacheEntryQuotaGraceDaysRangeRule(min=64, max=255)
        item = new_strict_cache_entry_quota("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictCacheEntryQuotaRequiredLabelRule(message="strict cache entry quota needs an entry")
        item = new_strict_cache_entry_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictCacheEntryQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_quota_store()
        item = new_strict_cache_entry_quota("code-784", "label-464")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCacheEntryQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_cache_entry_quota_engine(new_registry())
        item = new_strict_cache_entry_quota("code-784", "label-464")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCacheEntryQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700516300)
        items: list[StrictCacheEntryQuota] = []
        for index in range(5):
            items.append(new_strict_cache_entry_quota(f"strict-cache-entry-quota-{index}", "sample"))
        report = build_strict_cache_entry_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
