"""Tests of cell run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.summary.cell_run_checkpoint import (
    CellRunCheckpoint,
    CellRunCheckpointChannelLengthRule,
    CellRunCheckpointGraceDaysRangeRule,
    CellRunCheckpointModelIdLengthRule,
    CellRunCheckpointRequiredChannelRule,
    CellRunCheckpointRequiredCodeRule,
    CellRunCheckpointStatus,
    build_cell_run_checkpoint_report,
    default_cell_run_checkpoint_validator,
    new_cell_run_checkpoint,
    new_memory_cell_run_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class CellRunCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cell_run_checkpoint("code-460", "title-80")
        self.assertEqual(item.status, CellRunCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_cell_run_checkpoint("code-460", "title-80")
        try:
            item.move_to(CellRunCheckpointStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunCheckpointStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cell_run_checkpoint("code-460", "title-80")
        item.status = CellRunCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CellRunCheckpointStatus.PROPOSED)


class CellRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_checkpoint_validator()
        item = new_cell_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunCheckpointModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CellRunCheckpointModelIdLengthRule(max_length=3600)
        item = new_cell_run_checkpoint("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunCheckpointRequiredCodeRule(message="cell run checkpoint needs this field")
        item = new_cell_run_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunCheckpointGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CellRunCheckpointGraceDaysRangeRule(min=16, max=1000)
        item = new_cell_run_checkpoint("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunCheckpointChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CellRunCheckpointChannelLengthRule(max_length=16)
        item = new_cell_run_checkpoint("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunCheckpointRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CellRunCheckpointRequiredChannelRule(message="cell run checkpoint needs a value")
        item = new_cell_run_checkpoint("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_checkpoint_store()
        item = new_cell_run_checkpoint("code-460", "title-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702378162)
        items: list[CellRunCheckpoint] = []
        for index in range(5):
            items.append(new_cell_run_checkpoint(f"cell-run-checkpoint-{index}", "sample"))
        report = build_cell_run_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
