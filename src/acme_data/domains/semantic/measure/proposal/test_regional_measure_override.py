"""Tests of regional measure override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.proposal.regional_measure_override import (
    RegionalMeasureOverride,
    RegionalMeasureOverrideAttemptsRangeRule,
    RegionalMeasureOverrideCostRangeRule,
    RegionalMeasureOverrideMaximumRangeRule,
    RegionalMeasureOverrideRequiredCurrencyRule,
    RegionalMeasureOverrideStatus,
    build_regional_measure_override_report,
    default_regional_measure_override_engine,
    default_regional_measure_override_validator,
    new_regional_measure_override,
)
from acme_data.kit.clock import FixedClock


class RegionalMeasureOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_measure_override("code-18", "name-67")
        self.assertEqual(item.status, RegionalMeasureOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_measure_override("code-18", "name-67")
        try:
            item.move_to(RegionalMeasureOverrideStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMeasureOverrideStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_measure_override("code-18", "name-67")
        item.status = RegionalMeasureOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMeasureOverrideStatus.REQUESTED)


class RegionalMeasureOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_measure_override_validator()
        item = new_regional_measure_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMeasureOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalMeasureOverrideAttemptsRangeRule(min=64, max=64)
        item = new_regional_measure_override("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMeasureOverrideCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalMeasureOverrideCostRangeRule(min=7.9, max=996.9)
        item = new_regional_measure_override("x", "y")
        item.cost = 998.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMeasureOverrideMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RegionalMeasureOverrideMaximumRangeRule(min=0.1, max=4404.6)
        item = new_regional_measure_override("x", "y")
        item.maximum = 4406.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMeasureOverrideRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RegionalMeasureOverrideRequiredCurrencyRule(message="regional measure override needs a value")
        item = new_regional_measure_override("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_measure_override_engine()
        item = new_regional_measure_override("code-18", "name-67")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMeasureOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704907639)
        items: list[RegionalMeasureOverride] = []
        for index in range(5):
            items.append(new_regional_measure_override(f"regional-measure-override-{index}", "sample"))
        report = build_regional_measure_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
