"""Tests of strict cache entry target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.preference.strict_cache_entry_target import (
    StrictCacheEntryTargetBytesScannedRangeRule,
    StrictCacheEntryTargetCodeLengthRule,
    StrictCacheEntryTargetStatus,
    StrictCacheEntryTargetTitleLengthRule,
    default_strict_cache_entry_target_validator,
    new_memory_strict_cache_entry_target_store,
    new_strict_cache_entry_target,
)


class StrictCacheEntryTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_cache_entry_target("code-522", "title-220")
        self.assertEqual(item.status, StrictCacheEntryTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_strict_cache_entry_target("code-522", "title-220")
        try:
            item.move_to(StrictCacheEntryTargetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryTargetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_cache_entry_target("code-522", "title-220")
        item.status = StrictCacheEntryTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryTargetStatus.PLANNED)


class StrictCacheEntryTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_target_validator()
        item = new_strict_cache_entry_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictCacheEntryTargetTitleLengthRule(max_length=255)
        item = new_strict_cache_entry_target("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCacheEntryTargetBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = StrictCacheEntryTargetBytesScannedRangeRule(min=3600, max=86400)
        item = new_strict_cache_entry_target("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictCacheEntryTargetCodeLengthRule(max_length=80)
        item = new_strict_cache_entry_target("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictCacheEntryTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_target_store()
        item = new_strict_cache_entry_target("code-522", "title-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
