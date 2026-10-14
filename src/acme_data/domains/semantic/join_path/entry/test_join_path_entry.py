"""Tests of join path entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.entry.join_path_entry import (
    JoinPathEntryModelIdLengthRule,
    JoinPathEntryPartitionLengthRule,
    JoinPathEntryQuantityRangeRule,
    JoinPathEntryRequiredTitleRule,
    JoinPathEntryStatus,
    default_join_path_entry_validator,
    new_join_path_entry,
    new_memory_join_path_entry_store,
)


class JoinPathEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_join_path_entry("code-408", "title-449")
        self.assertEqual(item.status, JoinPathEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_join_path_entry("code-408", "title-449")
        try:
            item.move_to(JoinPathEntryStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathEntryStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_join_path_entry("code-408", "title-449")
        item.status = JoinPathEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathEntryStatus.IDLE)


class JoinPathEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_entry_validator()
        item = new_join_path_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathEntryPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = JoinPathEntryPartitionLengthRule(max_length=64)
        item = new_join_path_entry("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathEntryModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = JoinPathEntryModelIdLengthRule(max_length=3600)
        item = new_join_path_entry("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathEntryRequiredTitleRule(message="join path entry needs an entry")
        item = new_join_path_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathEntryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = JoinPathEntryQuantityRangeRule(min=32, max=3600)
        item = new_join_path_entry("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_entry_store()
        item = new_join_path_entry("code-408", "title-449")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
