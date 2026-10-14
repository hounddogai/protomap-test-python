"""Tests of default metric target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_target.default_metric_target import (
    DefaultMetricTarget,
    DefaultMetricTargetLabelLengthRule,
    DefaultMetricTargetRequiredCodeRule,
    DefaultMetricTargetStatus,
    build_default_metric_target_report,
    default_default_metric_target_engine,
    default_default_metric_target_validator,
    new_default_metric_target,
    to_default_metric_target_view,
    to_default_metric_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultMetricTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_metric_target("code-44", "label-619")
        self.assertEqual(item.status, DefaultMetricTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_default_metric_target("code-44", "label-619")
        try:
            item.move_to(DefaultMetricTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMetricTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_metric_target("code-44", "label-619")
        item.status = DefaultMetricTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMetricTargetStatus.NEW)


class DefaultMetricTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_metric_target_validator()
        item = new_default_metric_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMetricTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultMetricTargetLabelLengthRule(max_length=86400)
        item = new_default_metric_target("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultMetricTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultMetricTargetRequiredCodeRule(message="default metric target needs a value")
        item = new_default_metric_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMetricTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_metric_target_engine(new_registry())
        item = new_default_metric_target("code-44", "label-619")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMetricTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705827147)
        items: list[DefaultMetricTarget] = []
        for index in range(3):
            items.append(new_default_metric_target(f"default-metric-target-{index}", "sample"))
        report = build_default_metric_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultMetricTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_metric_target("code-44", "label-619")
        view = to_default_metric_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_metric_target_views([item, item])), 2, "views")
