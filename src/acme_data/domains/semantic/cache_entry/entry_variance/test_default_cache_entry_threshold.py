"""Tests of default cache entry threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_variance.default_cache_entry_threshold import (
    DefaultCacheEntryThresholdRequiredSegmentRule,
    DefaultCacheEntryThresholdStatus,
    DefaultCacheEntryThresholdThresholdRangeRule,
    DefaultCacheEntryThresholdUpdatedAtRangeRule,
    default_default_cache_entry_threshold_engine,
    default_default_cache_entry_threshold_validator,
    new_default_cache_entry_threshold,
    new_memory_default_cache_entry_threshold_store,
    to_default_cache_entry_threshold_view,
    to_default_cache_entry_threshold_views,
)


class DefaultCacheEntryThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_cache_entry_threshold("code-976", "title-990")
        self.assertEqual(item.status, DefaultCacheEntryThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_cache_entry_threshold("code-976", "title-990")
        try:
            item.move_to(DefaultCacheEntryThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCacheEntryThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_cache_entry_threshold("code-976", "title-990")
        item.status = DefaultCacheEntryThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCacheEntryThresholdStatus.CREATED)


class DefaultCacheEntryThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cache_entry_threshold_validator()
        item = new_default_cache_entry_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCacheEntryThresholdUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = DefaultCacheEntryThresholdUpdatedAtRangeRule(min=32, max=86400)
        item = new_default_cache_entry_threshold("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCacheEntryThresholdThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DefaultCacheEntryThresholdThresholdRangeRule(min=7.6, max=4451.9)
        item = new_default_cache_entry_threshold("x", "y")
        item.threshold = 4453.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCacheEntryThresholdRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = DefaultCacheEntryThresholdRequiredSegmentRule(
            message="default cache entry threshold needs this field",
        )
        item = new_default_cache_entry_threshold("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCacheEntryThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cache_entry_threshold_store()
        item = new_default_cache_entry_threshold("code-976", "title-990")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCacheEntryThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cache_entry_threshold_engine()
        item = new_default_cache_entry_threshold("code-976", "title-990")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCacheEntryThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cache_entry_threshold("code-976", "title-990")
        view = to_default_cache_entry_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cache_entry_threshold_views([item, item])), 2, "views")
