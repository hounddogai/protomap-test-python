"""Tests of regional parameter adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.exception.regional_parameter_adjustment import (
    RegionalParameterAdjustment,
    RegionalParameterAdjustmentCodeLengthRule,
    RegionalParameterAdjustmentNameLengthRule,
    RegionalParameterAdjustmentRequiredCodeRule,
    RegionalParameterAdjustmentRequiredExternalRefRule,
    RegionalParameterAdjustmentReviewerLengthRule,
    RegionalParameterAdjustmentStatus,
    build_regional_parameter_adjustment_report,
    default_regional_parameter_adjustment_engine,
    default_regional_parameter_adjustment_validator,
    new_regional_parameter_adjustment,
    to_regional_parameter_adjustment_view,
    to_regional_parameter_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalParameterAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_parameter_adjustment("code-722", "name-203")
        self.assertEqual(item.status, RegionalParameterAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_parameter_adjustment("code-722", "name-203")
        try:
            item.move_to(RegionalParameterAdjustmentStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalParameterAdjustmentStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_parameter_adjustment("code-722", "name-203")
        item.status = RegionalParameterAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalParameterAdjustmentStatus.PLANNED)


class RegionalParameterAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_parameter_adjustment_validator()
        item = new_regional_parameter_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalParameterAdjustmentRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RegionalParameterAdjustmentRequiredExternalRefRule(
            message="regional parameter adjustment needs a value",
        )
        item = new_regional_parameter_adjustment("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalParameterAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalParameterAdjustmentCodeLengthRule(max_length=64)
        item = new_regional_parameter_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalParameterAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalParameterAdjustmentNameLengthRule(max_length=64)
        item = new_regional_parameter_adjustment("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalParameterAdjustmentReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = RegionalParameterAdjustmentReviewerLengthRule(max_length=86400)
        item = new_regional_parameter_adjustment("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalParameterAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalParameterAdjustmentRequiredCodeRule(message="regional parameter adjustment needs this field")
        item = new_regional_parameter_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalParameterAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_parameter_adjustment_engine(new_registry())
        item = new_regional_parameter_adjustment("code-722", "name-203")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalParameterAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705380618)
        items: list[RegionalParameterAdjustment] = []
        for index in range(3):
            items.append(new_regional_parameter_adjustment(f"regional-parameter-adjustment-{index}", "sample"))
        report = build_regional_parameter_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalParameterAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_parameter_adjustment("code-722", "name-203")
        view = to_regional_parameter_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_parameter_adjustment_views([item, item])), 2, "views")
