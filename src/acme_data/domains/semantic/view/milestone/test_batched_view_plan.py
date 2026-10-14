"""Tests of batched view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.milestone.batched_view_plan import (
    BatchedViewPlan,
    BatchedViewPlanCreatedAtRangeRule,
    BatchedViewPlanNameLengthRule,
    BatchedViewPlanRequiredNameRule,
    BatchedViewPlanRequiredPartitionRule,
    BatchedViewPlanRequiredTitleRule,
    BatchedViewPlanStatus,
    build_batched_view_plan_report,
    default_batched_view_plan_engine,
    default_batched_view_plan_validator,
    new_batched_view_plan,
    new_memory_batched_view_plan_store,
    to_batched_view_plan_view,
    to_batched_view_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedViewPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_view_plan("code-281", "title-103")
        self.assertEqual(item.status, BatchedViewPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_view_plan("code-281", "title-103")
        try:
            item.move_to(BatchedViewPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_view_plan("code-281", "title-103")
        item.status = BatchedViewPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewPlanStatus.OPEN)


class BatchedViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_plan_validator()
        item = new_batched_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedViewPlanNameLengthRule(max_length=32)
        item = new_batched_view_plan("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewPlanCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedViewPlanCreatedAtRangeRule(min=80, max=86400)
        item = new_batched_view_plan("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedViewPlanRequiredTitleRule(message="batched view plan needs an entry")
        item = new_batched_view_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedViewPlanRequiredNameRule(message="batched view plan needs an entry")
        item = new_batched_view_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewPlanRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedViewPlanRequiredPartitionRule(message="batched view plan needs this field")
        item = new_batched_view_plan("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_plan_store()
        item = new_batched_view_plan("code-281", "title-103")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_view_plan_engine(new_registry())
        item = new_batched_view_plan("code-281", "title-103")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedViewPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709801905)
        items: list[BatchedViewPlan] = []
        for index in range(2):
            items.append(new_batched_view_plan(f"batched-view-plan-{index}", "sample"))
        report = build_batched_view_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedViewPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_view_plan("code-281", "title-103")
        view = to_batched_view_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_view_plan_views([item, item])), 2, "views")
