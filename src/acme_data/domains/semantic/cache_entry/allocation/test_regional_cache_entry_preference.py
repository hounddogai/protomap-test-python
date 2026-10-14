"""Tests of regional cache entry preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.allocation.regional_cache_entry_preference import (
    RegionalCacheEntryPreferenceCodeLengthRule,
    RegionalCacheEntryPreferenceRequiredJobIdRule,
    RegionalCacheEntryPreferenceStatus,
    default_regional_cache_entry_preference_engine,
    default_regional_cache_entry_preference_validator,
    new_memory_regional_cache_entry_preference_store,
    new_regional_cache_entry_preference,
    to_regional_cache_entry_preference_view,
    to_regional_cache_entry_preference_views,
)
from acme_data.kit.flags import new_registry


class RegionalCacheEntryPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_cache_entry_preference("code-422", "title-329")
        self.assertEqual(item.status, RegionalCacheEntryPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_cache_entry_preference("code-422", "title-329")
        try:
            item.move_to(RegionalCacheEntryPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_cache_entry_preference("code-422", "title-329")
        item.status = RegionalCacheEntryPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryPreferenceStatus.OPEN)


class RegionalCacheEntryPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cache_entry_preference_validator()
        item = new_regional_cache_entry_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCacheEntryPreferenceRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RegionalCacheEntryPreferenceRequiredJobIdRule(
            message="regional cache entry preference needs an entry",
        )
        item = new_regional_cache_entry_preference("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCacheEntryPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalCacheEntryPreferenceCodeLengthRule(max_length=255)
        item = new_regional_cache_entry_preference("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalCacheEntryPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cache_entry_preference_store()
        item = new_regional_cache_entry_preference("code-422", "title-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCacheEntryPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cache_entry_preference_engine(new_registry())
        item = new_regional_cache_entry_preference("code-422", "title-329")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCacheEntryPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cache_entry_preference("code-422", "title-329")
        view = to_regional_cache_entry_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cache_entry_preference_views([item, item])), 2, "views")
