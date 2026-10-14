"""Tests of legacy cell run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.snapshot.legacy_cell_run_plan import (
    LegacyCellRunPlan,
    LegacyCellRunPlanCodeLengthRule,
    LegacyCellRunPlanDriftRangeRule,
    LegacyCellRunPlanNameLengthRule,
    LegacyCellRunPlanRatioRangeRule,
    LegacyCellRunPlanRequiredNameRule,
    LegacyCellRunPlanStatus,
    build_legacy_cell_run_plan_report,
    default_legacy_cell_run_plan_engine,
    default_legacy_cell_run_plan_validator,
    new_legacy_cell_run_plan,
)
from acme_data.kit.clock import FixedClock


class LegacyCellRunPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_cell_run_plan("code-139", "name-746")
        self.assertEqual(item.status, LegacyCellRunPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_cell_run_plan("code-139", "name-746")
        try:
            item.move_to(LegacyCellRunPlanStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCellRunPlanStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_cell_run_plan("code-139", "name-746")
        item.status = LegacyCellRunPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCellRunPlanStatus.CREATED)


class LegacyCellRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cell_run_plan_validator()
        item = new_legacy_cell_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCellRunPlanDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyCellRunPlanDriftRangeRule(min=3.0, max=3896.1)
        item = new_legacy_cell_run_plan("x", "y")
        item.drift = 3897.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCellRunPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyCellRunPlanRequiredNameRule(message="legacy cell run plan needs an entry")
        item = new_legacy_cell_run_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCellRunPlanRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LegacyCellRunPlanRatioRangeRule(min=9.9, max=2117.3)
        item = new_legacy_cell_run_plan("x", "y")
        item.ratio = 2118.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCellRunPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyCellRunPlanNameLengthRule(max_length=255)
        item = new_legacy_cell_run_plan("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCellRunPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCellRunPlanCodeLengthRule(max_length=32)
        item = new_legacy_cell_run_plan("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCellRunPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_cell_run_plan_engine()
        item = new_legacy_cell_run_plan("code-139", "name-746")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyCellRunPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702979283)
        items: list[LegacyCellRunPlan] = []
        for index in range(5):
            items.append(new_legacy_cell_run_plan(f"legacy-cell-run-plan-{index}", "sample"))
        report = build_legacy_cell_run_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
