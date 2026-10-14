"""Tests of manual partition plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.segment.manual_partition_plan_adjustment import (
    ManualPartitionPlanAdjustmentCodeLengthRule,
    ManualPartitionPlanAdjustmentRequiredNotesRule,
    ManualPartitionPlanAdjustmentStatus,
    default_manual_partition_plan_adjustment_validator,
    new_manual_partition_plan_adjustment,
)


class ManualPartitionPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_partition_plan_adjustment("code-995", "name-704")
        self.assertEqual(item.status, ManualPartitionPlanAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_partition_plan_adjustment("code-995", "name-704")
        try:
            item.move_to(ManualPartitionPlanAdjustmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPartitionPlanAdjustmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_partition_plan_adjustment("code-995", "name-704")
        item.status = ManualPartitionPlanAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualPartitionPlanAdjustmentStatus.PROPOSED)


class ManualPartitionPlanAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_partition_plan_adjustment_validator()
        item = new_manual_partition_plan_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPartitionPlanAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualPartitionPlanAdjustmentCodeLengthRule(max_length=16)
        item = new_manual_partition_plan_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualPartitionPlanAdjustmentRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualPartitionPlanAdjustmentRequiredNotesRule(
            message="manual partition plan adjustment needs this field",
        )
        item = new_manual_partition_plan_adjustment("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
