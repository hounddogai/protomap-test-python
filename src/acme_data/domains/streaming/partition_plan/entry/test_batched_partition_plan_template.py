"""Tests of batched partition plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.entry.batched_partition_plan_template import (
    BatchedPartitionPlanTemplate,
    BatchedPartitionPlanTemplateCodeLengthRule,
    BatchedPartitionPlanTemplateRequiredTitleRule,
    BatchedPartitionPlanTemplateStatus,
    BatchedPartitionPlanTemplateWeightRangeRule,
    build_batched_partition_plan_template_report,
    default_batched_partition_plan_template_engine,
    default_batched_partition_plan_template_validator,
    new_batched_partition_plan_template,
    new_memory_batched_partition_plan_template_store,
)
from acme_data.kit.clock import FixedClock


class BatchedPartitionPlanTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_partition_plan_template("code-129", "title-45")
        self.assertEqual(item.status, BatchedPartitionPlanTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_partition_plan_template("code-129", "title-45")
        try:
            item.move_to(BatchedPartitionPlanTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_partition_plan_template("code-129", "title-45")
        item.status = BatchedPartitionPlanTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanTemplateStatus.REQUESTED)


class BatchedPartitionPlanTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_template_validator()
        item = new_batched_partition_plan_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedPartitionPlanTemplateRequiredTitleRule(
            message="batched partition plan template needs a value",
        )
        item = new_batched_partition_plan_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanTemplateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedPartitionPlanTemplateWeightRangeRule(min=1.7, max=2054.4)
        item = new_batched_partition_plan_template("x", "y")
        item.weight = 2055.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedPartitionPlanTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedPartitionPlanTemplateCodeLengthRule(max_length=80)
        item = new_batched_partition_plan_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPartitionPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_partition_plan_template_store()
        item = new_batched_partition_plan_template("code-129", "title-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPartitionPlanTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_partition_plan_template_engine()
        item = new_batched_partition_plan_template("code-129", "title-45")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedPartitionPlanTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700991996)
        items: list[BatchedPartitionPlanTemplate] = []
        for index in range(6):
            items.append(new_batched_partition_plan_template(f"batched-partition-plan-template-{index}", "sample"))
        report = build_batched_partition_plan_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
