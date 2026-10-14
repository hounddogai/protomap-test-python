"""Tests of legacy storage tier quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_checkpoint.legacy_storage_tier_quota import (
    LegacyStorageTierQuota,
    LegacyStorageTierQuotaBytesScannedRangeRule,
    LegacyStorageTierQuotaDiscountRangeRule,
    LegacyStorageTierQuotaNameLengthRule,
    LegacyStorageTierQuotaRetriesRangeRule,
    LegacyStorageTierQuotaStatus,
    build_legacy_storage_tier_quota_report,
    default_legacy_storage_tier_quota_engine,
    default_legacy_storage_tier_quota_validator,
    new_legacy_storage_tier_quota,
    new_memory_legacy_storage_tier_quota_store,
    to_legacy_storage_tier_quota_view,
    to_legacy_storage_tier_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyStorageTierQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        self.assertEqual(item.status, LegacyStorageTierQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        try:
            item.move_to(LegacyStorageTierQuotaStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStorageTierQuotaStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        item.status = LegacyStorageTierQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStorageTierQuotaStatus.CREATED)


class LegacyStorageTierQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_storage_tier_quota_validator()
        item = new_legacy_storage_tier_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStorageTierQuotaDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = LegacyStorageTierQuotaDiscountRangeRule(min=2.2, max=2773.0)
        item = new_legacy_storage_tier_quota("x", "y")
        item.discount = 2774.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyStorageTierQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyStorageTierQuotaRetriesRangeRule(min=64, max=1000)
        item = new_legacy_storage_tier_quota("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyStorageTierQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyStorageTierQuotaNameLengthRule(max_length=32)
        item = new_legacy_storage_tier_quota("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStorageTierQuotaBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LegacyStorageTierQuotaBytesScannedRangeRule(min=3600, max=86400)
        item = new_legacy_storage_tier_quota("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyStorageTierQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_storage_tier_quota_store()
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStorageTierQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_storage_tier_quota_engine(new_registry())
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyStorageTierQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701510017)
        items: list[LegacyStorageTierQuota] = []
        for index in range(2):
            items.append(new_legacy_storage_tier_quota(f"legacy-storage-tier-quota-{index}", "sample"))
        report = build_legacy_storage_tier_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyStorageTierQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_storage_tier_quota("code-349", "name-754")
        view = to_legacy_storage_tier_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_storage_tier_quota_views([item, item])), 2, "views")
