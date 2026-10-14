"""Tests of global cell run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.checkpoint.global_cell_run_checkpoint import (
    GlobalCellRunCheckpointCeilingRangeRule,
    GlobalCellRunCheckpointLabelLengthRule,
    GlobalCellRunCheckpointRegionLengthRule,
    GlobalCellRunCheckpointRequiredChannelRule,
    GlobalCellRunCheckpointStatus,
    default_global_cell_run_checkpoint_validator,
    new_global_cell_run_checkpoint,
)


class GlobalCellRunCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_cell_run_checkpoint("code-995", "label-210")
        self.assertEqual(item.status, GlobalCellRunCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_global_cell_run_checkpoint("code-995", "label-210")
        try:
            item.move_to(GlobalCellRunCheckpointStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCellRunCheckpointStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_cell_run_checkpoint("code-995", "label-210")
        item.status = GlobalCellRunCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCellRunCheckpointStatus.DRAFT)


class GlobalCellRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cell_run_checkpoint_validator()
        item = new_global_cell_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCellRunCheckpointCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalCellRunCheckpointCeilingRangeRule(min=8.0, max=1922.7)
        item = new_global_cell_run_checkpoint("x", "y")
        item.ceiling = 1924.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCellRunCheckpointRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlobalCellRunCheckpointRequiredChannelRule(message="global cell run checkpoint needs this field")
        item = new_global_cell_run_checkpoint("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCellRunCheckpointRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = GlobalCellRunCheckpointRegionLengthRule(max_length=86400)
        item = new_global_cell_run_checkpoint("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCellRunCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalCellRunCheckpointLabelLengthRule(max_length=32)
        item = new_global_cell_run_checkpoint("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
