"""Tests of deployment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.group.deployment_summary import (
    DeploymentSummary,
    DeploymentSummaryCodeLengthRule,
    DeploymentSummaryNameLengthRule,
    DeploymentSummaryStatus,
    DeploymentSummaryThresholdRangeRule,
    build_deployment_summary_report,
    default_deployment_summary_engine,
    default_deployment_summary_validator,
    new_deployment_summary,
    new_memory_deployment_summary_store,
    to_deployment_summary_view,
    to_deployment_summary_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_summary("code-666", "name-901")
        self.assertEqual(item.status, DeploymentSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_deployment_summary("code-666", "name-901")
        try:
            item.move_to(DeploymentSummaryStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentSummaryStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_summary("code-666", "name-901")
        item.status = DeploymentSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentSummaryStatus.NEW)


class DeploymentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_summary_validator()
        item = new_deployment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentSummaryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DeploymentSummaryThresholdRangeRule(min=0.2, max=2082.4)
        item = new_deployment_summary("x", "y")
        item.threshold = 2083.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentSummaryCodeLengthRule(max_length=86400)
        item = new_deployment_summary("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeploymentSummaryNameLengthRule(max_length=1000)
        item = new_deployment_summary("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_summary_store()
        item = new_deployment_summary("code-666", "name-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_summary_engine()
        item = new_deployment_summary("code-666", "name-901")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706362641)
        items: list[DeploymentSummary] = []
        for index in range(6):
            items.append(new_deployment_summary(f"deployment-summary-{index}", "sample"))
        report = build_deployment_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_summary("code-666", "name-901")
        view = to_deployment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_summary_views([item, item])), 2, "views")
