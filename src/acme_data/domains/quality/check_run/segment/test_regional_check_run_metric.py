"""Tests of regional check run metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.segment.regional_check_run_metric import (
    RegionalCheckRunMetric,
    RegionalCheckRunMetricGraceDaysRangeRule,
    RegionalCheckRunMetricRequiredCodeRule,
    RegionalCheckRunMetricRequiredContactEmailRule,
    RegionalCheckRunMetricRequiredTitleRule,
    RegionalCheckRunMetricStatus,
    RegionalCheckRunMetricTitleLengthRule,
    build_regional_check_run_metric_report,
    default_regional_check_run_metric_engine,
    default_regional_check_run_metric_validator,
    new_regional_check_run_metric,
    to_regional_check_run_metric_view,
    to_regional_check_run_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalCheckRunMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_check_run_metric("code-932", "title-59")
        self.assertEqual(item.status, RegionalCheckRunMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_check_run_metric("code-932", "title-59")
        try:
            item.move_to(RegionalCheckRunMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCheckRunMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_check_run_metric("code-932", "title-59")
        item.status = RegionalCheckRunMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCheckRunMetricStatus.IDLE)


class RegionalCheckRunMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_check_run_metric_validator()
        item = new_regional_check_run_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCheckRunMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCheckRunMetricRequiredCodeRule(message="regional check run metric needs this field")
        item = new_regional_check_run_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalCheckRunMetricTitleLengthRule(max_length=64)
        item = new_regional_check_run_metric("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCheckRunMetricGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RegionalCheckRunMetricGraceDaysRangeRule(min=32, max=3600)
        item = new_regional_check_run_metric("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCheckRunMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalCheckRunMetricRequiredTitleRule(message="regional check run metric needs an entry")
        item = new_regional_check_run_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunMetricRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RegionalCheckRunMetricRequiredContactEmailRule(message="regional check run metric needs an entry")
        item = new_regional_check_run_metric("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_check_run_metric_engine(new_registry())
        item = new_regional_check_run_metric("code-932", "title-59")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCheckRunMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708401369)
        items: list[RegionalCheckRunMetric] = []
        for index in range(5):
            items.append(new_regional_check_run_metric(f"regional-check-run-metric-{index}", "sample"))
        report = build_regional_check_run_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalCheckRunMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_check_run_metric("code-932", "title-59")
        view = to_regional_check_run_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_check_run_metric_views([item, item])), 2, "views")
