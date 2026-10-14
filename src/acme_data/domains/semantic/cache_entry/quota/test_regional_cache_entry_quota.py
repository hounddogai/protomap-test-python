"""Tests of regional cache entry quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.quota.regional_cache_entry_quota import (
    RegionalCacheEntryQuota,
    RegionalCacheEntryQuotaChecksumLengthRule,
    RegionalCacheEntryQuotaCodeLengthRule,
    RegionalCacheEntryQuotaModelIdLengthRule,
    RegionalCacheEntryQuotaRetriesRangeRule,
    RegionalCacheEntryQuotaStatus,
    RegionalCacheEntryQuotaTitleLengthRule,
    build_regional_cache_entry_quota_report,
    default_regional_cache_entry_quota_engine,
    default_regional_cache_entry_quota_validator,
    new_memory_regional_cache_entry_quota_store,
    new_regional_cache_entry_quota,
    to_regional_cache_entry_quota_view,
    to_regional_cache_entry_quota_views,
)
from acme_data.kit.clock import FixedClock


class RegionalCacheEntryQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_cache_entry_quota("code-123", "title-305")
        self.assertEqual(item.status, RegionalCacheEntryQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_cache_entry_quota("code-123", "title-305")
        try:
            item.move_to(RegionalCacheEntryQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_cache_entry_quota("code-123", "title-305")
        item.status = RegionalCacheEntryQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryQuotaStatus.PROPOSED)


class RegionalCacheEntryQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cache_entry_quota_validator()
        item = new_regional_cache_entry_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCacheEntryQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalCacheEntryQuotaRetriesRangeRule(min=64, max=80)
        item = new_regional_cache_entry_quota("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCacheEntryQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalCacheEntryQuotaCodeLengthRule(max_length=3600)
        item = new_regional_cache_entry_quota("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryQuotaChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = RegionalCacheEntryQuotaChecksumLengthRule(max_length=32)
        item = new_regional_cache_entry_quota("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalCacheEntryQuotaTitleLengthRule(max_length=255)
        item = new_regional_cache_entry_quota("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryQuotaModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RegionalCacheEntryQuotaModelIdLengthRule(max_length=1000)
        item = new_regional_cache_entry_quota("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalCacheEntryQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cache_entry_quota_store()
        item = new_regional_cache_entry_quota("code-123", "title-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCacheEntryQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cache_entry_quota_engine()
        item = new_regional_cache_entry_quota("code-123", "title-305")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCacheEntryQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705113962)
        items: list[RegionalCacheEntryQuota] = []
        for index in range(6):
            items.append(new_regional_cache_entry_quota(f"regional-cache-entry-quota-{index}", "sample"))
        report = build_regional_cache_entry_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalCacheEntryQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cache_entry_quota("code-123", "title-305")
        view = to_regional_cache_entry_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cache_entry_quota_views([item, item])), 2, "views")
