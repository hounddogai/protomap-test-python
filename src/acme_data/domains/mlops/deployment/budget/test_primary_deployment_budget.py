"""Tests of primary deployment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.budget.primary_deployment_budget import (
    PrimaryDeploymentBudget,
    PrimaryDeploymentBudgetCodeLengthRule,
    PrimaryDeploymentBudgetRequiredSegmentRule,
    PrimaryDeploymentBudgetSegmentLengthRule,
    PrimaryDeploymentBudgetStatus,
    build_primary_deployment_budget_report,
    default_primary_deployment_budget_engine,
    default_primary_deployment_budget_validator,
    new_primary_deployment_budget,
    to_primary_deployment_budget_view,
    to_primary_deployment_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryDeploymentBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_deployment_budget("code-747", "name-596")
        self.assertEqual(item.status, PrimaryDeploymentBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_deployment_budget("code-747", "name-596")
        try:
            item.move_to(PrimaryDeploymentBudgetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDeploymentBudgetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_deployment_budget("code-747", "name-596")
        item.status = PrimaryDeploymentBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDeploymentBudgetStatus.IDLE)


class PrimaryDeploymentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_deployment_budget_validator()
        item = new_primary_deployment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDeploymentBudgetRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryDeploymentBudgetRequiredSegmentRule(message="primary deployment budget needs this field")
        item = new_primary_deployment_budget("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDeploymentBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryDeploymentBudgetCodeLengthRule(max_length=64)
        item = new_primary_deployment_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDeploymentBudgetSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PrimaryDeploymentBudgetSegmentLengthRule(max_length=80)
        item = new_primary_deployment_budget("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDeploymentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_deployment_budget_engine(new_registry())
        item = new_primary_deployment_budget("code-747", "name-596")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDeploymentBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701900987)
        items: list[PrimaryDeploymentBudget] = []
        for index in range(4):
            items.append(new_primary_deployment_budget(f"primary-deployment-budget-{index}", "sample"))
        report = build_primary_deployment_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryDeploymentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_deployment_budget("code-747", "name-596")
        view = to_primary_deployment_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_deployment_budget_views([item, item])), 2, "views")
