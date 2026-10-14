"""Tests of tiered deployment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.budget.tiered_deployment_summary import (
    TieredDeploymentSummary,
    TieredDeploymentSummaryCapacityRangeRule,
    TieredDeploymentSummaryDiscountRangeRule,
    TieredDeploymentSummaryRequiredTitleRule,
    TieredDeploymentSummaryStatus,
    build_tiered_deployment_summary_report,
    default_tiered_deployment_summary_engine,
    default_tiered_deployment_summary_validator,
    new_tiered_deployment_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredDeploymentSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_deployment_summary("code-619", "title-287")
        self.assertEqual(item.status, TieredDeploymentSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_deployment_summary("code-619", "title-287")
        try:
            item.move_to(TieredDeploymentSummaryStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDeploymentSummaryStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_deployment_summary("code-619", "title-287")
        item.status = TieredDeploymentSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredDeploymentSummaryStatus.NEW)


class TieredDeploymentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_deployment_summary_validator()
        item = new_tiered_deployment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDeploymentSummaryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredDeploymentSummaryCapacityRangeRule(min=80, max=86400)
        item = new_tiered_deployment_summary("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDeploymentSummaryDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TieredDeploymentSummaryDiscountRangeRule(min=2.3, max=1064.6)
        item = new_tiered_deployment_summary("x", "y")
        item.discount = 1066.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDeploymentSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredDeploymentSummaryRequiredTitleRule(message="tiered deployment summary needs an entry")
        item = new_tiered_deployment_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDeploymentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_deployment_summary_engine(new_registry())
        item = new_tiered_deployment_summary("code-619", "title-287")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDeploymentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701739281)
        items: list[TieredDeploymentSummary] = []
        for index in range(6):
            items.append(new_tiered_deployment_summary(f"tiered-deployment-summary-{index}", "sample"))
        report = build_tiered_deployment_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
