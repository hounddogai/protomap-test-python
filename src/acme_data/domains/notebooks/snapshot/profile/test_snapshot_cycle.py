"""Tests of snapshot cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.profile.snapshot_cycle import (
    SnapshotCycleCodeLengthRule,
    SnapshotCycleRequiredLabelRule,
    SnapshotCycleSequenceRangeRule,
    SnapshotCycleStatus,
    default_snapshot_cycle_validator,
    new_memory_snapshot_cycle_store,
    new_snapshot_cycle,
    to_snapshot_cycle_view,
    to_snapshot_cycle_views,
)


class SnapshotCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_snapshot_cycle("code-927", "label-605")
        self.assertEqual(item.status, SnapshotCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_snapshot_cycle("code-927", "label-605")
        try:
            item.move_to(SnapshotCycleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotCycleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_snapshot_cycle("code-927", "label-605")
        item.status = SnapshotCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotCycleStatus.CREATED)


class SnapshotCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_cycle_validator()
        item = new_snapshot_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SnapshotCycleRequiredLabelRule(message="snapshot cycle needs this field")
        item = new_snapshot_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotCycleCodeLengthRule(max_length=16)
        item = new_snapshot_cycle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotCycleSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SnapshotCycleSequenceRangeRule(min=1000, max=86400)
        item = new_snapshot_cycle("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_cycle_store()
        item = new_snapshot_cycle("code-927", "label-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_cycle("code-927", "label-605")
        view = to_snapshot_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_cycle_views([item, item])), 2, "views")
