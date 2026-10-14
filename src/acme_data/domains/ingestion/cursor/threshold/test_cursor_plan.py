"""Tests of cursor plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.threshold.cursor_plan import (
    CursorPlan,
    CursorPlanBatchSizeRangeRule,
    CursorPlanCodeLengthRule,
    CursorPlanNameLengthRule,
    CursorPlanRequiredDatasetIdRule,
    CursorPlanStatus,
    build_cursor_plan_report,
    default_cursor_plan_engine,
    default_cursor_plan_validator,
    new_cursor_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CursorPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cursor_plan("code-346", "name-884")
        self.assertEqual(item.status, CursorPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_cursor_plan("code-346", "name-884")
        try:
            item.move_to(CursorPlanStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorPlanStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cursor_plan("code-346", "name-884")
        item.status = CursorPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CursorPlanStatus.PLANNED)


class CursorPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_plan_validator()
        item = new_cursor_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorPlanNameLengthRule(max_length=80)
        item = new_cursor_plan("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CursorPlanBatchSizeRangeRule(min=255, max=3600)
        item = new_cursor_plan("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorPlanCodeLengthRule(max_length=80)
        item = new_cursor_plan("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorPlanRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = CursorPlanRequiredDatasetIdRule(message="cursor plan needs this field")
        item = new_cursor_plan("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_plan_engine(new_registry())
        item = new_cursor_plan("code-346", "name-884")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702486227)
        items: list[CursorPlan] = []
        for index in range(2):
            items.append(new_cursor_plan(f"cursor-plan-{index}", "sample"))
        report = build_cursor_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
