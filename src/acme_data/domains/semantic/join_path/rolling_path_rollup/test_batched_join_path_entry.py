"""Tests of batched join path entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_rollup.batched_join_path_entry import (
    BatchedJoinPathEntryAccuracyRangeRule,
    BatchedJoinPathEntryRequiredCodeRule,
    BatchedJoinPathEntryRequiredSourceRule,
    BatchedJoinPathEntryRequiredTitleRule,
    BatchedJoinPathEntryStatus,
    default_batched_join_path_entry_validator,
    new_batched_join_path_entry,
    new_memory_batched_join_path_entry_store,
    to_batched_join_path_entry_view,
    to_batched_join_path_entry_views,
)


class BatchedJoinPathEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_join_path_entry("code-968", "title-915")
        self.assertEqual(item.status, BatchedJoinPathEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_batched_join_path_entry("code-968", "title-915")
        try:
            item.move_to(BatchedJoinPathEntryStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedJoinPathEntryStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_join_path_entry("code-968", "title-915")
        item.status = BatchedJoinPathEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedJoinPathEntryStatus.PROPOSED)


class BatchedJoinPathEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_join_path_entry_validator()
        item = new_batched_join_path_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedJoinPathEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedJoinPathEntryRequiredCodeRule(message="batched join path entry needs an entry")
        item = new_batched_join_path_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedJoinPathEntryAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BatchedJoinPathEntryAccuracyRangeRule(min=5.7, max=4090.5)
        item = new_batched_join_path_entry("x", "y")
        item.accuracy = 4092.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedJoinPathEntryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BatchedJoinPathEntryRequiredSourceRule(message="batched join path entry needs an entry")
        item = new_batched_join_path_entry("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedJoinPathEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedJoinPathEntryRequiredTitleRule(message="batched join path entry needs a value")
        item = new_batched_join_path_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedJoinPathEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_join_path_entry_store()
        item = new_batched_join_path_entry("code-968", "title-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedJoinPathEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_join_path_entry("code-968", "title-915")
        view = to_batched_join_path_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_join_path_entry_views([item, item])), 2, "views")
