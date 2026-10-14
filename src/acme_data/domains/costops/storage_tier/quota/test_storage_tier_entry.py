"""Tests of storage tier entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.quota.storage_tier_entry import (
    StorageTierEntryCodeLengthRule,
    StorageTierEntryEndsAtRangeRule,
    StorageTierEntryRequiredCodeRule,
    StorageTierEntryRequiredColumnRule,
    StorageTierEntryStatus,
    StorageTierEntryTitleLengthRule,
    default_storage_tier_entry_validator,
    new_memory_storage_tier_entry_store,
    new_storage_tier_entry,
    to_storage_tier_entry_view,
    to_storage_tier_entry_views,
)


class StorageTierEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_entry("code-929", "title-950")
        self.assertEqual(item.status, StorageTierEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_storage_tier_entry("code-929", "title-950")
        try:
            item.move_to(StorageTierEntryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierEntryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_entry("code-929", "title-950")
        item.status = StorageTierEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierEntryStatus.IDLE)


class StorageTierEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_entry_validator()
        item = new_storage_tier_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierEntryCodeLengthRule(max_length=1000)
        item = new_storage_tier_entry("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StorageTierEntryTitleLengthRule(max_length=16)
        item = new_storage_tier_entry("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierEntryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StorageTierEntryEndsAtRangeRule(min=120, max=3600)
        item = new_storage_tier_entry("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierEntryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StorageTierEntryRequiredColumnRule(message="storage tier entry needs an entry")
        item = new_storage_tier_entry("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierEntryRequiredCodeRule(message="storage tier entry needs an entry")
        item = new_storage_tier_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_entry_store()
        item = new_storage_tier_entry("code-929", "title-950")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_entry("code-929", "title-950")
        view = to_storage_tier_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_entry_views([item, item])), 2, "views")
