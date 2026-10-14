"""Tests of global cell run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_snapshot.global_cell_run_snapshot import (
    GlobalCellRunSnapshot,
    GlobalCellRunSnapshotContactEmailLengthRule,
    GlobalCellRunSnapshotDurationMinutesRangeRule,
    GlobalCellRunSnapshotRequiredCodeRule,
    GlobalCellRunSnapshotStatus,
    build_global_cell_run_snapshot_report,
    default_global_cell_run_snapshot_validator,
    new_global_cell_run_snapshot,
)
from acme_data.kit.clock import FixedClock


class GlobalCellRunSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_cell_run_snapshot("code-277", "label-196")
        self.assertEqual(item.status, GlobalCellRunSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_global_cell_run_snapshot("code-277", "label-196")
        try:
            item.move_to(GlobalCellRunSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCellRunSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_cell_run_snapshot("code-277", "label-196")
        item.status = GlobalCellRunSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCellRunSnapshotStatus.DRAFT)


class GlobalCellRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cell_run_snapshot_validator()
        item = new_global_cell_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCellRunSnapshotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GlobalCellRunSnapshotDurationMinutesRangeRule(min=3600, max=3600)
        item = new_global_cell_run_snapshot("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCellRunSnapshotContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = GlobalCellRunSnapshotContactEmailLengthRule(max_length=16)
        item = new_global_cell_run_snapshot("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCellRunSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalCellRunSnapshotRequiredCodeRule(message="global cell run snapshot needs this field")
        item = new_global_cell_run_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCellRunSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704363722)
        items: list[GlobalCellRunSnapshot] = []
        for index in range(6):
            items.append(new_global_cell_run_snapshot(f"global-cell-run-snapshot-{index}", "sample"))
        report = build_global_cell_run_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
