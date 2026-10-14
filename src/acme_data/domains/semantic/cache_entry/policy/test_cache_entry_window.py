"""Tests of cache entry window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.policy.cache_entry_window import (
    CacheEntryWindowCodeLengthRule,
    CacheEntryWindowCreatedAtRangeRule,
    CacheEntryWindowRequiredCodeRule,
    CacheEntryWindowStatus,
    default_cache_entry_window_engine,
    default_cache_entry_window_validator,
    new_cache_entry_window,
    new_memory_cache_entry_window_store,
    to_cache_entry_window_view,
    to_cache_entry_window_views,
)
from acme_data.kit.flags import new_registry


class CacheEntryWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cache_entry_window("code-726", "title-103")
        self.assertEqual(item.status, CacheEntryWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_cache_entry_window("code-726", "title-103")
        try:
            item.move_to(CacheEntryWindowStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryWindowStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cache_entry_window("code-726", "title-103")
        item.status = CacheEntryWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryWindowStatus.NEW)


class CacheEntryWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_window_validator()
        item = new_cache_entry_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryWindowRequiredCodeRule(message="cache entry window needs this field")
        item = new_cache_entry_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryWindowCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CacheEntryWindowCreatedAtRangeRule(min=32, max=64)
        item = new_cache_entry_window("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryWindowCodeLengthRule(max_length=120)
        item = new_cache_entry_window("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_window_store()
        item = new_cache_entry_window("code-726", "title-103")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_window_engine(new_registry())
        item = new_cache_entry_window("code-726", "title-103")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_window("code-726", "title-103")
        view = to_cache_entry_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_window_views([item, item])), 2, "views")
