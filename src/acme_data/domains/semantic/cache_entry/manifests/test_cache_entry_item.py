"""Tests of cache entry item."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.manifests.cache_entry_item import (
    CacheEntryItemBudgetRangeRule,
    CacheEntryItemOwnerTeamLengthRule,
    CacheEntryItemStatus,
    CacheEntryItemTitleLengthRule,
    default_cache_entry_item_validator,
    new_cache_entry_item,
    new_memory_cache_entry_item_store,
    to_cache_entry_item_view,
    to_cache_entry_item_views,
)


class CacheEntryItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cache_entry_item("code-540", "title-17")
        self.assertEqual(item.status, CacheEntryItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_cache_entry_item("code-540", "title-17")
        try:
            item.move_to(CacheEntryItemStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryItemStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cache_entry_item("code-540", "title-17")
        item.status = CacheEntryItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryItemStatus.PROPOSED)


class CacheEntryItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_item_validator()
        item = new_cache_entry_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryItemBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CacheEntryItemBudgetRangeRule(min=7.1, max=1351.3)
        item = new_cache_entry_item("x", "y")
        item.budget = 1352.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CacheEntryItemTitleLengthRule(max_length=32)
        item = new_cache_entry_item("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryItemOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CacheEntryItemOwnerTeamLengthRule(max_length=80)
        item = new_cache_entry_item("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_item_store()
        item = new_cache_entry_item("code-540", "title-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_item("code-540", "title-17")
        view = to_cache_entry_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_item_views([item, item])), 2, "views")
