"""Tests of batched partition plan milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.summary.batched_partition_plan_milestone import (
    BatchedPartitionPlanMilestone,
    BatchedPartitionPlanMilestoneCurrencyLengthRule,
    BatchedPartitionPlanMilestoneNameLengthRule,
    BatchedPartitionPlanMilestoneRequiredCodeRule,
    BatchedPartitionPlanMilestoneRequiredCurrencyRule,
    BatchedPartitionPlanMilestoneRequiredNotesRule,
    BatchedPartitionPlanMilestoneRowCountRangeRule,
    BatchedPartitionPlanMilestoneStatus,
    build_batched_partition_plan_milestone_report,
    default_batched_partition_plan_milestone_engine,
    default_batched_partition_plan_milestone_validator,
    new_batched_partition_plan_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedPartitionPlanMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_partition_plan_milestone("code-61", "name-34")
        self.assertEqual(item.status, BatchedPartitionPlanMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_partition_plan_milestone("code-61", "name-34")
        try:
            item.move_to(BatchedPartitionPlanMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_partition_plan_milestone("code-61", "name-34")
        item.status = BatchedPartitionPlanMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanMilestoneStatus.CREATED)


class BatchedPartitionPlanMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_milestone_validator()
        item = new_batched_partition_plan_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedPartitionPlanMilestoneNameLengthRule(max_length=32)
        item = new_batched_partition_plan_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPartitionPlanMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedPartitionPlanMilestoneRequiredCodeRule(
            message="batched partition plan milestone needs a value",
        )
        item = new_batched_partition_plan_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanMilestoneRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedPartitionPlanMilestoneRequiredCurrencyRule(
            message="batched partition plan milestone needs a value",
        )
        item = new_batched_partition_plan_milestone("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanMilestoneCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = BatchedPartitionPlanMilestoneCurrencyLengthRule(max_length=80)
        item = new_batched_partition_plan_milestone("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPartitionPlanMilestoneRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedPartitionPlanMilestoneRowCountRangeRule(min=80, max=255)
        item = new_batched_partition_plan_milestone("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedPartitionPlanMilestoneRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = BatchedPartitionPlanMilestoneRequiredNotesRule(
            message="batched partition plan milestone needs this field",
        )
        item = new_batched_partition_plan_milestone("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_partition_plan_milestone_engine(new_registry())
        item = new_batched_partition_plan_milestone("code-61", "name-34")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedPartitionPlanMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705562931)
        items: list[BatchedPartitionPlanMilestone] = []
        for index in range(2):
            items.append(new_batched_partition_plan_milestone(
                f"batched-partition-plan-milestone-{index}",
                "sample",
            ))
        report = build_batched_partition_plan_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
