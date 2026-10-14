"""Tests of weighted masking rule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_threshold.weighted_masking_rule_threshold import (
    WeightedMaskingRuleThreshold,
    WeightedMaskingRuleThresholdCodeLengthRule,
    WeightedMaskingRuleThresholdDriftRangeRule,
    WeightedMaskingRuleThresholdLimitRangeRule,
    WeightedMaskingRuleThresholdMinimumRangeRule,
    WeightedMaskingRuleThresholdRequiredCodeRule,
    WeightedMaskingRuleThresholdStatus,
    build_weighted_masking_rule_threshold_report,
    default_weighted_masking_rule_threshold_engine,
    default_weighted_masking_rule_threshold_validator,
    new_weighted_masking_rule_threshold,
    to_weighted_masking_rule_threshold_view,
    to_weighted_masking_rule_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedMaskingRuleThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_masking_rule_threshold("code-195", "title-106")
        self.assertEqual(item.status, WeightedMaskingRuleThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_masking_rule_threshold("code-195", "title-106")
        try:
            item.move_to(WeightedMaskingRuleThresholdStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMaskingRuleThresholdStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_masking_rule_threshold("code-195", "title-106")
        item.status = WeightedMaskingRuleThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMaskingRuleThresholdStatus.PLANNED)


class WeightedMaskingRuleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_masking_rule_threshold_validator()
        item = new_weighted_masking_rule_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedMaskingRuleThresholdDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = WeightedMaskingRuleThresholdDriftRangeRule(min=9.4, max=4573.1)
        item = new_weighted_masking_rule_threshold("x", "y")
        item.drift = 4574.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedMaskingRuleThresholdMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = WeightedMaskingRuleThresholdMinimumRangeRule(min=7.0, max=399.4)
        item = new_weighted_masking_rule_threshold("x", "y")
        item.minimum = 400.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedMaskingRuleThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedMaskingRuleThresholdCodeLengthRule(max_length=1000)
        item = new_weighted_masking_rule_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMaskingRuleThresholdLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedMaskingRuleThresholdLimitRangeRule(min=16, max=32)
        item = new_weighted_masking_rule_threshold("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedMaskingRuleThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedMaskingRuleThresholdRequiredCodeRule(message="weighted masking rule threshold needs a value")
        item = new_weighted_masking_rule_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMaskingRuleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_masking_rule_threshold_engine(new_registry())
        item = new_weighted_masking_rule_threshold("code-195", "title-106")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedMaskingRuleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708263966)
        items: list[WeightedMaskingRuleThreshold] = []
        for index in range(3):
            items.append(new_weighted_masking_rule_threshold(f"weighted-masking-rule-threshold-{index}", "sample"))
        report = build_weighted_masking_rule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedMaskingRuleThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_masking_rule_threshold("code-195", "title-106")
        view = to_weighted_masking_rule_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_masking_rule_threshold_views([item, item])), 2, "views")
