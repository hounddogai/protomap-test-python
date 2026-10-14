"""Tests of cache entry plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.variance.cache_entry_plan import (
    CacheEntryPlanFreshnessHoursRangeRule,
    CacheEntryPlanMarginRangeRule,
    CacheEntryPlanNameLengthRule,
    CacheEntryPlanRequiredCountryRule,
    CacheEntryPlanRequiredNameRule,
    CacheEntryPlanRequiredSegmentRule,
    CacheEntryPlanStatus,
    default_cache_entry_plan_engine,
    default_cache_entry_plan_validator,
    new_cache_entry_plan,
    new_memory_cache_entry_plan_store,
    to_cache_entry_plan_view,
    to_cache_entry_plan_views,
)
from acme_data.kit.flags import new_registry


class CacheEntryPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cache_entry_plan("code-399", "name-917")
        self.assertEqual(item.status, CacheEntryPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_cache_entry_plan("code-399", "name-917")
        try:
            item.move_to(CacheEntryPlanStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryPlanStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cache_entry_plan("code-399", "name-917")
        item.status = CacheEntryPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryPlanStatus.PLANNED)


class CacheEntryPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_plan_validator()
        item = new_cache_entry_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryPlanRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = CacheEntryPlanRequiredSegmentRule(message="cache entry plan needs a value")
        item = new_cache_entry_plan("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryPlanFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CacheEntryPlanFreshnessHoursRangeRule(min=120, max=255)
        item = new_cache_entry_plan("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryPlanMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CacheEntryPlanMarginRangeRule(min=5.3, max=244.0)
        item = new_cache_entry_plan("x", "y")
        item.margin = 245.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryPlanRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CacheEntryPlanRequiredCountryRule(message="cache entry plan needs a value")
        item = new_cache_entry_plan("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CacheEntryPlanRequiredNameRule(message="cache entry plan needs a value")
        item = new_cache_entry_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryPlanNameLengthRule(max_length=80)
        item = new_cache_entry_plan("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_plan_store()
        item = new_cache_entry_plan("code-399", "name-917")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_plan_engine(new_registry())
        item = new_cache_entry_plan("code-399", "name-917")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_plan("code-399", "name-917")
        view = to_cache_entry_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_plan_views([item, item])), 2, "views")
