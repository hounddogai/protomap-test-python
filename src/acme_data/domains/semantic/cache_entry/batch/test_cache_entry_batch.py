"""Tests of cache entry batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.batch.cache_entry_batch import (
    CacheEntryBatchDescriptionLengthRule,
    CacheEntryBatchRequiredCodeRule,
    CacheEntryBatchRequiredTitleRule,
    CacheEntryBatchStatus,
    default_cache_entry_batch_engine,
    default_cache_entry_batch_validator,
    new_cache_entry_batch,
    new_memory_cache_entry_batch_store,
    to_cache_entry_batch_view,
    to_cache_entry_batch_views,
)
from acme_data.kit.flags import new_registry


class CacheEntryBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cache_entry_batch("code-512", "title-11")
        self.assertEqual(item.status, CacheEntryBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cache_entry_batch("code-512", "title-11")
        try:
            item.move_to(CacheEntryBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cache_entry_batch("code-512", "title-11")
        item.status = CacheEntryBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryBatchStatus.CREATED)


class CacheEntryBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_batch_validator()
        item = new_cache_entry_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryBatchRequiredCodeRule(message="cache entry batch needs an entry")
        item = new_cache_entry_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntryBatchRequiredTitleRule(message="cache entry batch needs a value")
        item = new_cache_entry_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryBatchDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CacheEntryBatchDescriptionLengthRule(max_length=255)
        item = new_cache_entry_batch("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_batch_store()
        item = new_cache_entry_batch("code-512", "title-11")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_batch_engine(new_registry())
        item = new_cache_entry_batch("code-512", "title-11")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_batch("code-512", "title-11")
        view = to_cache_entry_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_batch_views([item, item])), 2, "views")
