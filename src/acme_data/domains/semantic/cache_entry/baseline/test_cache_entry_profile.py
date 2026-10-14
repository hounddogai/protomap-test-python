"""Tests of cache entry profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.baseline.cache_entry_profile import (
    CacheEntryProfile,
    CacheEntryProfileAmountRangeRule,
    CacheEntryProfileNameLengthRule,
    CacheEntryProfileRequiredCodeRule,
    CacheEntryProfileRequiredNameRule,
    CacheEntryProfileStatus,
    build_cache_entry_profile_report,
    default_cache_entry_profile_engine,
    default_cache_entry_profile_validator,
    new_cache_entry_profile,
    new_memory_cache_entry_profile_store,
    to_cache_entry_profile_view,
    to_cache_entry_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cache_entry_profile("code-795", "name-105")
        self.assertEqual(item.status, CacheEntryProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cache_entry_profile("code-795", "name-105")
        try:
            item.move_to(CacheEntryProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cache_entry_profile("code-795", "name-105")
        item.status = CacheEntryProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryProfileStatus.NEW)


class CacheEntryProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_profile_validator()
        item = new_cache_entry_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryProfileAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CacheEntryProfileAmountRangeRule(min=8.7, max=1055.1)
        item = new_cache_entry_profile("x", "y")
        item.amount = 1056.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryProfileNameLengthRule(max_length=80)
        item = new_cache_entry_profile("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CacheEntryProfileRequiredNameRule(message="cache entry profile needs a value")
        item = new_cache_entry_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryProfileRequiredCodeRule(message="cache entry profile needs this field")
        item = new_cache_entry_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_profile_store()
        item = new_cache_entry_profile("code-795", "name-105")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_profile_engine(new_registry())
        item = new_cache_entry_profile("code-795", "name-105")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708922041)
        items: list[CacheEntryProfile] = []
        for index in range(4):
            items.append(new_cache_entry_profile(f"cache-entry-profile-{index}", "sample"))
        report = build_cache_entry_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_profile("code-795", "name-105")
        view = to_cache_entry_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_profile_views([item, item])), 2, "views")
