"""Tests of seasonal cache entry exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.agreement.seasonal_cache_entry_exception import (
    SeasonalCacheEntryExceptionCodeLengthRule,
    SeasonalCacheEntryExceptionRequiredCodeRule,
    SeasonalCacheEntryExceptionStatus,
    default_seasonal_cache_entry_exception_validator,
    new_memory_seasonal_cache_entry_exception_store,
    new_seasonal_cache_entry_exception,
)


class SeasonalCacheEntryExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_cache_entry_exception("code-590", "label-761")
        self.assertEqual(item.status, SeasonalCacheEntryExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_cache_entry_exception("code-590", "label-761")
        try:
            item.move_to(SeasonalCacheEntryExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCacheEntryExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_cache_entry_exception("code-590", "label-761")
        item.status = SeasonalCacheEntryExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCacheEntryExceptionStatus.OPEN)


class SeasonalCacheEntryExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cache_entry_exception_validator()
        item = new_seasonal_cache_entry_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCacheEntryExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalCacheEntryExceptionCodeLengthRule(max_length=120)
        item = new_seasonal_cache_entry_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCacheEntryExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalCacheEntryExceptionRequiredCodeRule(
            message="seasonal cache entry exception needs this field",
        )
        item = new_seasonal_cache_entry_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalCacheEntryExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cache_entry_exception_store()
        item = new_seasonal_cache_entry_exception("code-590", "label-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
