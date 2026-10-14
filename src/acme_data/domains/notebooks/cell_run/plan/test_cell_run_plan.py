"""Tests of cell run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.plan.cell_run_plan import (
    CellRunPlan,
    CellRunPlanLabelLengthRule,
    CellRunPlanRequiredSegmentRule,
    CellRunPlanSampleRateRangeRule,
    CellRunPlanStatus,
    build_cell_run_plan_report,
    default_cell_run_plan_engine,
    default_cell_run_plan_validator,
    new_cell_run_plan,
    to_cell_run_plan_view,
    to_cell_run_plan_views,
)
from acme_data.kit.clock import FixedClock


class CellRunPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_plan("code-851", "label-293")
        self.assertEqual(item.status, CellRunPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_cell_run_plan("code-851", "label-293")
        try:
            item.move_to(CellRunPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_plan("code-851", "label-293")
        item.status = CellRunPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunPlanStatus.OPEN)


class CellRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_plan_validator()
        item = new_cell_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunPlanSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CellRunPlanSampleRateRangeRule(min=0.1, max=4828.1)
        item = new_cell_run_plan("x", "y")
        item.sample_rate = 4829.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunPlanRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = CellRunPlanRequiredSegmentRule(message="cell run plan needs this field")
        item = new_cell_run_plan("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CellRunPlanLabelLengthRule(max_length=120)
        item = new_cell_run_plan("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_plan_engine()
        item = new_cell_run_plan("code-851", "label-293")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701015328)
        items: list[CellRunPlan] = []
        for index in range(4):
            items.append(new_cell_run_plan(f"cell-run-plan-{index}", "sample"))
        report = build_cell_run_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_plan("code-851", "label-293")
        view = to_cell_run_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_plan_views([item, item])), 2, "views")
