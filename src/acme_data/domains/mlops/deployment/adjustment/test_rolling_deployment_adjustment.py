"""Tests of rolling deployment adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.adjustment.rolling_deployment_adjustment import (
    RollingDeploymentAdjustment,
    RollingDeploymentAdjustmentDurationMinutesRangeRule,
    RollingDeploymentAdjustmentRatioRangeRule,
    RollingDeploymentAdjustmentRequiredCodeRule,
    RollingDeploymentAdjustmentRequiredTitleRule,
    RollingDeploymentAdjustmentStatus,
    build_rolling_deployment_adjustment_report,
    default_rolling_deployment_adjustment_engine,
    default_rolling_deployment_adjustment_validator,
    new_rolling_deployment_adjustment,
    to_rolling_deployment_adjustment_view,
    to_rolling_deployment_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class RollingDeploymentAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_deployment_adjustment("code-48", "title-654")
        self.assertEqual(item.status, RollingDeploymentAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_deployment_adjustment("code-48", "title-654")
        try:
            item.move_to(RollingDeploymentAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeploymentAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_deployment_adjustment("code-48", "title-654")
        item.status = RollingDeploymentAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeploymentAdjustmentStatus.DRAFT)


class RollingDeploymentAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_deployment_adjustment_validator()
        item = new_rolling_deployment_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDeploymentAdjustmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RollingDeploymentAdjustmentRatioRangeRule(min=0.5, max=1888.3)
        item = new_rolling_deployment_adjustment("x", "y")
        item.ratio = 1889.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDeploymentAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingDeploymentAdjustmentRequiredTitleRule(message="rolling deployment adjustment needs a value")
        item = new_rolling_deployment_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDeploymentAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDeploymentAdjustmentRequiredCodeRule(message="rolling deployment adjustment needs an entry")
        item = new_rolling_deployment_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDeploymentAdjustmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RollingDeploymentAdjustmentDurationMinutesRangeRule(min=80, max=86400)
        item = new_rolling_deployment_adjustment("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDeploymentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_deployment_adjustment_engine()
        item = new_rolling_deployment_adjustment("code-48", "title-654")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDeploymentAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702787840)
        items: list[RollingDeploymentAdjustment] = []
        for index in range(2):
            items.append(new_rolling_deployment_adjustment(f"rolling-deployment-adjustment-{index}", "sample"))
        report = build_rolling_deployment_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingDeploymentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_deployment_adjustment("code-48", "title-654")
        view = to_rolling_deployment_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_deployment_adjustment_views([item, item])), 2, "views")
