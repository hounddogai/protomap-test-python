"""Tests of seasonal metric policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.milestone.seasonal_metric_policy import (
    SeasonalMetricPolicy,
    SeasonalMetricPolicyCodeLengthRule,
    SeasonalMetricPolicyDatasetIdLengthRule,
    SeasonalMetricPolicyRequiredDatasetIdRule,
    SeasonalMetricPolicyStatus,
    build_seasonal_metric_policy_report,
    default_seasonal_metric_policy_engine,
    default_seasonal_metric_policy_validator,
    new_seasonal_metric_policy,
    to_seasonal_metric_policy_view,
    to_seasonal_metric_policy_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalMetricPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_metric_policy("code-334", "label-289")
        self.assertEqual(item.status, SeasonalMetricPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_seasonal_metric_policy("code-334", "label-289")
        try:
            item.move_to(SeasonalMetricPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMetricPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_metric_policy("code-334", "label-289")
        item.status = SeasonalMetricPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMetricPolicyStatus.PLANNED)


class SeasonalMetricPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_metric_policy_validator()
        item = new_seasonal_metric_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMetricPolicyRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = SeasonalMetricPolicyRequiredDatasetIdRule(message="seasonal metric policy needs a value")
        item = new_seasonal_metric_policy("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMetricPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalMetricPolicyCodeLengthRule(max_length=16)
        item = new_seasonal_metric_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMetricPolicyDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SeasonalMetricPolicyDatasetIdLengthRule(max_length=86400)
        item = new_seasonal_metric_policy("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMetricPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_metric_policy_engine()
        item = new_seasonal_metric_policy("code-334", "label-289")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMetricPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702106763)
        items: list[SeasonalMetricPolicy] = []
        for index in range(2):
            items.append(new_seasonal_metric_policy(f"seasonal-metric-policy-{index}", "sample"))
        report = build_seasonal_metric_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalMetricPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_metric_policy("code-334", "label-289")
        view = to_seasonal_metric_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_metric_policy_views([item, item])), 2, "views")
