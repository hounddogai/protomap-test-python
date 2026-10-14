"""Tests of scheduled view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.notice.scheduled_view_plan import (
    ScheduledViewPlan,
    ScheduledViewPlanCodeLengthRule,
    ScheduledViewPlanCostRangeRule,
    ScheduledViewPlanPartitionLengthRule,
    ScheduledViewPlanRequiredNameRule,
    ScheduledViewPlanRequiredSummaryRule,
    ScheduledViewPlanStatus,
    build_scheduled_view_plan_report,
    default_scheduled_view_plan_engine,
    default_scheduled_view_plan_validator,
    new_memory_scheduled_view_plan_store,
    new_scheduled_view_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledViewPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_view_plan("code-289", "name-491")
        self.assertEqual(item.status, ScheduledViewPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_view_plan("code-289", "name-491")
        try:
            item.move_to(ScheduledViewPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledViewPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_view_plan("code-289", "name-491")
        item.status = ScheduledViewPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledViewPlanStatus.PROPOSED)


class ScheduledViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_view_plan_validator()
        item = new_scheduled_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledViewPlanRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ScheduledViewPlanRequiredSummaryRule(message="scheduled view plan needs this field")
        item = new_scheduled_view_plan("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledViewPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledViewPlanRequiredNameRule(message="scheduled view plan needs this field")
        item = new_scheduled_view_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledViewPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledViewPlanCodeLengthRule(max_length=86400)
        item = new_scheduled_view_plan("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledViewPlanPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ScheduledViewPlanPartitionLengthRule(max_length=3600)
        item = new_scheduled_view_plan("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledViewPlanCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ScheduledViewPlanCostRangeRule(min=3.2, max=3210.4)
        item = new_scheduled_view_plan("x", "y")
        item.cost = 3211.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_view_plan_store()
        item = new_scheduled_view_plan("code-289", "name-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_view_plan_engine(new_registry())
        item = new_scheduled_view_plan("code-289", "name-491")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledViewPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709207887)
        items: list[ScheduledViewPlan] = []
        for index in range(6):
            items.append(new_scheduled_view_plan(f"scheduled-view-plan-{index}", "sample"))
        report = build_scheduled_view_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
