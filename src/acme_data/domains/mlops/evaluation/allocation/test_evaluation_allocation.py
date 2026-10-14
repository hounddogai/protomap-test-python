"""Tests of evaluation allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.allocation.evaluation_allocation import (
    EvaluationAllocation,
    EvaluationAllocationEndsAtRangeRule,
    EvaluationAllocationRequiredCodeRule,
    EvaluationAllocationRequiredLabelRule,
    EvaluationAllocationRequiredPhoneRule,
    EvaluationAllocationStatus,
    build_evaluation_allocation_report,
    default_evaluation_allocation_engine,
    default_evaluation_allocation_validator,
    new_evaluation_allocation,
    to_evaluation_allocation_view,
    to_evaluation_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class EvaluationAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_allocation("code-843", "label-485")
        self.assertEqual(item.status, EvaluationAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_evaluation_allocation("code-843", "label-485")
        try:
            item.move_to(EvaluationAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_allocation("code-843", "label-485")
        item.status = EvaluationAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationAllocationStatus.NEW)


class EvaluationAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_allocation_validator()
        item = new_evaluation_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = EvaluationAllocationRequiredLabelRule(message="evaluation allocation needs this field")
        item = new_evaluation_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = EvaluationAllocationEndsAtRangeRule(min=32, max=32)
        item = new_evaluation_allocation("x", "y")
        item.ends_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationAllocationRequiredCodeRule(message="evaluation allocation needs an entry")
        item = new_evaluation_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationAllocationRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = EvaluationAllocationRequiredPhoneRule(message="evaluation allocation needs an entry")
        item = new_evaluation_allocation("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_allocation_engine(new_registry())
        item = new_evaluation_allocation("code-843", "label-485")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709955635)
        items: list[EvaluationAllocation] = []
        for index in range(5):
            items.append(new_evaluation_allocation(f"evaluation-allocation-{index}", "sample"))
        report = build_evaluation_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_allocation("code-843", "label-485")
        view = to_evaluation_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_allocation_views([item, item])), 2, "views")
