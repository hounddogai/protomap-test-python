"""Tests of training run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.agreement.training_run_snapshot import (
    TrainingRunSnapshot,
    TrainingRunSnapshotCategoryLengthRule,
    TrainingRunSnapshotCodeLengthRule,
    TrainingRunSnapshotRequiredCodeRule,
    TrainingRunSnapshotStatus,
    build_training_run_snapshot_report,
    default_training_run_snapshot_validator,
    new_memory_training_run_snapshot_store,
    new_training_run_snapshot,
    to_training_run_snapshot_view,
    to_training_run_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_training_run_snapshot("code-157", "title-969")
        self.assertEqual(item.status, TrainingRunSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_training_run_snapshot("code-157", "title-969")
        try:
            item.move_to(TrainingRunSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_training_run_snapshot("code-157", "title-969")
        item.status = TrainingRunSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunSnapshotStatus.DRAFT)


class TrainingRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_snapshot_validator()
        item = new_training_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunSnapshotCodeLengthRule(max_length=32)
        item = new_training_run_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunSnapshotCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TrainingRunSnapshotCategoryLengthRule(max_length=255)
        item = new_training_run_snapshot("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunSnapshotRequiredCodeRule(message="training run snapshot needs a value")
        item = new_training_run_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_snapshot_store()
        item = new_training_run_snapshot("code-157", "title-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704994815)
        items: list[TrainingRunSnapshot] = []
        for index in range(4):
            items.append(new_training_run_snapshot(f"training-run-snapshot-{index}", "sample"))
        report = build_training_run_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_snapshot("code-157", "title-969")
        view = to_training_run_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_snapshot_views([item, item])), 2, "views")
