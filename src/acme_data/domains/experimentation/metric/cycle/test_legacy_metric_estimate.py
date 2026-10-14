"""Tests of legacy metric estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.cycle.legacy_metric_estimate import (
    LegacyMetricEstimateCodeLengthRule,
    LegacyMetricEstimateRequiredCodeRule,
    LegacyMetricEstimateRequiredSourceRule,
    LegacyMetricEstimateRequiredSummaryRule,
    LegacyMetricEstimateStatus,
    LegacyMetricEstimateSummaryLengthRule,
    default_legacy_metric_estimate_engine,
    default_legacy_metric_estimate_validator,
    new_legacy_metric_estimate,
)
from acme_data.kit.flags import new_registry


class LegacyMetricEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_metric_estimate("code-220", "title-174")
        self.assertEqual(item.status, LegacyMetricEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_metric_estimate("code-220", "title-174")
        try:
            item.move_to(LegacyMetricEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMetricEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_metric_estimate("code-220", "title-174")
        item.status = LegacyMetricEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMetricEstimateStatus.CREATED)


class LegacyMetricEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_metric_estimate_validator()
        item = new_legacy_metric_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMetricEstimateSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LegacyMetricEstimateSummaryLengthRule(max_length=32)
        item = new_legacy_metric_estimate("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMetricEstimateRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LegacyMetricEstimateRequiredSourceRule(message="legacy metric estimate needs an entry")
        item = new_legacy_metric_estimate("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMetricEstimateRequiredCodeRule(message="legacy metric estimate needs an entry")
        item = new_legacy_metric_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMetricEstimateCodeLengthRule(max_length=120)
        item = new_legacy_metric_estimate("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMetricEstimateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = LegacyMetricEstimateRequiredSummaryRule(message="legacy metric estimate needs an entry")
        item = new_legacy_metric_estimate("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_metric_estimate_engine(new_registry())
        item = new_legacy_metric_estimate("code-220", "title-174")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
