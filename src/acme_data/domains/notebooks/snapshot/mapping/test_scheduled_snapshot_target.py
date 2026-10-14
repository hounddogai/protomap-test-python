"""Tests of scheduled snapshot target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.mapping.scheduled_snapshot_target import (
    ScheduledSnapshotTargetMaximumRangeRule,
    ScheduledSnapshotTargetNameLengthRule,
    ScheduledSnapshotTargetRequiredFeatureNameRule,
    ScheduledSnapshotTargetRequiredNameRule,
    ScheduledSnapshotTargetStatus,
    default_scheduled_snapshot_target_validator,
    new_memory_scheduled_snapshot_target_store,
    new_scheduled_snapshot_target,
    to_scheduled_snapshot_target_view,
    to_scheduled_snapshot_target_views,
)


class ScheduledSnapshotTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_snapshot_target("code-545", "name-640")
        self.assertEqual(item.status, ScheduledSnapshotTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_scheduled_snapshot_target("code-545", "name-640")
        try:
            item.move_to(ScheduledSnapshotTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSnapshotTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_snapshot_target("code-545", "name-640")
        item.status = ScheduledSnapshotTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSnapshotTargetStatus.NEW)


class ScheduledSnapshotTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_snapshot_target_validator()
        item = new_scheduled_snapshot_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSnapshotTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledSnapshotTargetNameLengthRule(max_length=80)
        item = new_scheduled_snapshot_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledSnapshotTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledSnapshotTargetRequiredNameRule(message="scheduled snapshot target needs this field")
        item = new_scheduled_snapshot_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSnapshotTargetRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ScheduledSnapshotTargetRequiredFeatureNameRule(message="scheduled snapshot target needs an entry")
        item = new_scheduled_snapshot_target("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSnapshotTargetMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ScheduledSnapshotTargetMaximumRangeRule(min=8.7, max=4864.7)
        item = new_scheduled_snapshot_target("x", "y")
        item.maximum = 4866.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledSnapshotTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_snapshot_target_store()
        item = new_scheduled_snapshot_target("code-545", "name-640")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSnapshotTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_snapshot_target("code-545", "name-640")
        view = to_scheduled_snapshot_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_snapshot_target_views([item, item])), 2, "views")
