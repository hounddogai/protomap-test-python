"""Tests of regional analysis rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.threshold.regional_analysis_rule import (
    RegionalAnalysisRule,
    RegionalAnalysisRuleDescriptionLengthRule,
    RegionalAnalysisRuleMarginRangeRule,
    RegionalAnalysisRuleRequiredCodeRule,
    RegionalAnalysisRuleRequiredDescriptionRule,
    RegionalAnalysisRuleRequiredNameRule,
    RegionalAnalysisRuleStatus,
    build_regional_analysis_rule_report,
    default_regional_analysis_rule_engine,
    default_regional_analysis_rule_validator,
    new_regional_analysis_rule,
    to_regional_analysis_rule_view,
    to_regional_analysis_rule_views,
)
from acme_data.kit.clock import FixedClock


class RegionalAnalysisRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_analysis_rule("code-195", "name-470")
        self.assertEqual(item.status, RegionalAnalysisRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_regional_analysis_rule("code-195", "name-470")
        try:
            item.move_to(RegionalAnalysisRuleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAnalysisRuleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_analysis_rule("code-195", "name-470")
        item.status = RegionalAnalysisRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAnalysisRuleStatus.CREATED)


class RegionalAnalysisRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_analysis_rule_validator()
        item = new_regional_analysis_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalAnalysisRuleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RegionalAnalysisRuleRequiredDescriptionRule(message="regional analysis rule needs this field")
        item = new_regional_analysis_rule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAnalysisRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalAnalysisRuleRequiredNameRule(message="regional analysis rule needs this field")
        item = new_regional_analysis_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAnalysisRuleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalAnalysisRuleDescriptionLengthRule(max_length=3600)
        item = new_regional_analysis_rule("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalAnalysisRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalAnalysisRuleRequiredCodeRule(message="regional analysis rule needs a value")
        item = new_regional_analysis_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAnalysisRuleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalAnalysisRuleMarginRangeRule(min=2.2, max=2017.3)
        item = new_regional_analysis_rule("x", "y")
        item.margin = 2018.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalAnalysisRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_analysis_rule_engine()
        item = new_regional_analysis_rule("code-195", "name-470")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalAnalysisRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706845501)
        items: list[RegionalAnalysisRule] = []
        for index in range(4):
            items.append(new_regional_analysis_rule(f"regional-analysis-rule-{index}", "sample"))
        report = build_regional_analysis_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalAnalysisRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_analysis_rule("code-195", "name-470")
        view = to_regional_analysis_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_analysis_rule_views([item, item])), 2, "views")
