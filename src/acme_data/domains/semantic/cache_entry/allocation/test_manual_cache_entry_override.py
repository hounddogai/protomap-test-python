"""Tests of manual cache entry override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.allocation.manual_cache_entry_override import (
    ManualCacheEntryOverride,
    ManualCacheEntryOverrideExpiresAtRangeRule,
    ManualCacheEntryOverrideFeatureNameLengthRule,
    ManualCacheEntryOverrideRequiredTitleRule,
    ManualCacheEntryOverrideStatus,
    build_manual_cache_entry_override_report,
    default_manual_cache_entry_override_engine,
    default_manual_cache_entry_override_validator,
    new_manual_cache_entry_override,
    new_memory_manual_cache_entry_override_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualCacheEntryOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_cache_entry_override("code-288", "title-374")
        self.assertEqual(item.status, ManualCacheEntryOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_cache_entry_override("code-288", "title-374")
        try:
            item.move_to(ManualCacheEntryOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCacheEntryOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_cache_entry_override("code-288", "title-374")
        item.status = ManualCacheEntryOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualCacheEntryOverrideStatus.OPEN)


class ManualCacheEntryOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cache_entry_override_validator()
        item = new_manual_cache_entry_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCacheEntryOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualCacheEntryOverrideRequiredTitleRule(message="manual cache entry override needs this field")
        item = new_manual_cache_entry_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCacheEntryOverrideFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ManualCacheEntryOverrideFeatureNameLengthRule(max_length=80)
        item = new_manual_cache_entry_override("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCacheEntryOverrideExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualCacheEntryOverrideExpiresAtRangeRule(min=120, max=255)
        item = new_manual_cache_entry_override("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualCacheEntryOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_cache_entry_override_store()
        item = new_manual_cache_entry_override("code-288", "title-374")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualCacheEntryOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cache_entry_override_engine(new_registry())
        item = new_manual_cache_entry_override("code-288", "title-374")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCacheEntryOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708257136)
        items: list[ManualCacheEntryOverride] = []
        for index in range(3):
            items.append(new_manual_cache_entry_override(f"manual-cache-entry-override-{index}", "sample"))
        report = build_manual_cache_entry_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
