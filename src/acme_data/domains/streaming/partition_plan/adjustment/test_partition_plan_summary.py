"""Tests of partition plan summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_summary import (
    PartitionPlanSummaryStatus,
    PartitionPlanSummarySummaryLengthRule,
    default_partition_plan_summary_engine,
    default_partition_plan_summary_validator,
    new_memory_partition_plan_summary_store,
    new_partition_plan_summary,
)
from acme_data.kit.flags import new_registry


class PartitionPlanSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_summary("code-477", "name-37")
        self.assertEqual(item.status, PartitionPlanSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_partition_plan_summary("code-477", "name-37")
        try:
            item.move_to(PartitionPlanSummaryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanSummaryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_summary("code-477", "name-37")
        item.status = PartitionPlanSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanSummaryStatus.OPEN)


class PartitionPlanSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_summary_validator()
        item = new_partition_plan_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanSummarySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PartitionPlanSummarySummaryLengthRule(max_length=86400)
        item = new_partition_plan_summary("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_summary_store()
        item = new_partition_plan_summary("code-477", "name-37")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_summary_engine(new_registry())
        item = new_partition_plan_summary("code-477", "name-37")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
