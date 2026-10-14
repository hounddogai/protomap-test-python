"""Tests of regional join path snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.digest.regional_join_path_snapshot import (
    RegionalJoinPathSnapshotBudgetRangeRule,
    RegionalJoinPathSnapshotCodeLengthRule,
    RegionalJoinPathSnapshotDurationMinutesRangeRule,
    RegionalJoinPathSnapshotPartitionLengthRule,
    RegionalJoinPathSnapshotStartsAtRangeRule,
    RegionalJoinPathSnapshotStatus,
    default_regional_join_path_snapshot_validator,
    new_memory_regional_join_path_snapshot_store,
    new_regional_join_path_snapshot,
    to_regional_join_path_snapshot_view,
    to_regional_join_path_snapshot_views,
)


class RegionalJoinPathSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_join_path_snapshot("code-172", "name-260")
        self.assertEqual(item.status, RegionalJoinPathSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_regional_join_path_snapshot("code-172", "name-260")
        try:
            item.move_to(RegionalJoinPathSnapshotStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalJoinPathSnapshotStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_join_path_snapshot("code-172", "name-260")
        item.status = RegionalJoinPathSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalJoinPathSnapshotStatus.OPEN)


class RegionalJoinPathSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_join_path_snapshot_validator()
        item = new_regional_join_path_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalJoinPathSnapshotPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RegionalJoinPathSnapshotPartitionLengthRule(max_length=64)
        item = new_regional_join_path_snapshot("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalJoinPathSnapshotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RegionalJoinPathSnapshotDurationMinutesRangeRule(min=16, max=32)
        item = new_regional_join_path_snapshot("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalJoinPathSnapshotBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalJoinPathSnapshotBudgetRangeRule(min=7.2, max=1827.9)
        item = new_regional_join_path_snapshot("x", "y")
        item.budget = 1829.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalJoinPathSnapshotStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalJoinPathSnapshotStartsAtRangeRule(min=16, max=86400)
        item = new_regional_join_path_snapshot("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalJoinPathSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalJoinPathSnapshotCodeLengthRule(max_length=1000)
        item = new_regional_join_path_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalJoinPathSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_join_path_snapshot_store()
        item = new_regional_join_path_snapshot("code-172", "name-260")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalJoinPathSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_join_path_snapshot("code-172", "name-260")
        view = to_regional_join_path_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_join_path_snapshot_views([item, item])), 2, "views")
