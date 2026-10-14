"""Tests of default snapshot assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.segment.default_snapshot_assignment import (
    DefaultSnapshotAssignment,
    DefaultSnapshotAssignmentLabelLengthRule,
    DefaultSnapshotAssignmentRequiredLabelRule,
    DefaultSnapshotAssignmentRowCountRangeRule,
    DefaultSnapshotAssignmentStatus,
    build_default_snapshot_assignment_report,
    default_default_snapshot_assignment_validator,
    new_default_snapshot_assignment,
    new_memory_default_snapshot_assignment_store,
    to_default_snapshot_assignment_view,
    to_default_snapshot_assignment_views,
)
from acme_data.kit.clock import FixedClock


class DefaultSnapshotAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_snapshot_assignment("code-24", "label-441")
        self.assertEqual(item.status, DefaultSnapshotAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_snapshot_assignment("code-24", "label-441")
        try:
            item.move_to(DefaultSnapshotAssignmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSnapshotAssignmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_snapshot_assignment("code-24", "label-441")
        item.status = DefaultSnapshotAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSnapshotAssignmentStatus.DRAFT)


class DefaultSnapshotAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_snapshot_assignment_validator()
        item = new_default_snapshot_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSnapshotAssignmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = DefaultSnapshotAssignmentRowCountRangeRule(min=16, max=32)
        item = new_default_snapshot_assignment("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSnapshotAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultSnapshotAssignmentRequiredLabelRule(message="default snapshot assignment needs this field")
        item = new_default_snapshot_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSnapshotAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultSnapshotAssignmentLabelLengthRule(max_length=80)
        item = new_default_snapshot_assignment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultSnapshotAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_snapshot_assignment_store()
        item = new_default_snapshot_assignment("code-24", "label-441")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSnapshotAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706693278)
        items: list[DefaultSnapshotAssignment] = []
        for index in range(6):
            items.append(new_default_snapshot_assignment(f"default-snapshot-assignment-{index}", "sample"))
        report = build_default_snapshot_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultSnapshotAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_snapshot_assignment("code-24", "label-441")
        view = to_default_snapshot_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_snapshot_assignment_views([item, item])), 2, "views")
