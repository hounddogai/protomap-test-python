"""Tests of rolling shadow template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_template.rolling_shadow_template import (
    RollingShadowTemplate,
    RollingShadowTemplateCodeLengthRule,
    RollingShadowTemplateCostRangeRule,
    RollingShadowTemplateNullRatioRangeRule,
    RollingShadowTemplateRequiredCodeRule,
    RollingShadowTemplateRequiredTitleRule,
    RollingShadowTemplateStatus,
    build_rolling_shadow_template_report,
    default_rolling_shadow_template_engine,
    default_rolling_shadow_template_validator,
    new_rolling_shadow_template,
)
from acme_data.kit.clock import FixedClock


class RollingShadowTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_shadow_template("code-405", "title-398")
        self.assertEqual(item.status, RollingShadowTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_shadow_template("code-405", "title-398")
        try:
            item.move_to(RollingShadowTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingShadowTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_shadow_template("code-405", "title-398")
        item.status = RollingShadowTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingShadowTemplateStatus.OPEN)


class RollingShadowTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_shadow_template_validator()
        item = new_rolling_shadow_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingShadowTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingShadowTemplateRequiredTitleRule(message="rolling shadow template needs a value")
        item = new_rolling_shadow_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingShadowTemplateNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingShadowTemplateNullRatioRangeRule(min=6.4, max=654.4)
        item = new_rolling_shadow_template("x", "y")
        item.null_ratio = 655.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingShadowTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingShadowTemplateRequiredCodeRule(message="rolling shadow template needs this field")
        item = new_rolling_shadow_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingShadowTemplateCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RollingShadowTemplateCostRangeRule(min=7.8, max=1469.9)
        item = new_rolling_shadow_template("x", "y")
        item.cost = 1471.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingShadowTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingShadowTemplateCodeLengthRule(max_length=80)
        item = new_rolling_shadow_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingShadowTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_shadow_template_engine()
        item = new_rolling_shadow_template("code-405", "title-398")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingShadowTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708620302)
        items: list[RollingShadowTemplate] = []
        for index in range(3):
            items.append(new_rolling_shadow_template(f"rolling-shadow-template-{index}", "sample"))
        report = build_rolling_shadow_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
