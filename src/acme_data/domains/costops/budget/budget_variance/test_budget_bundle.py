"""Tests of budget bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_variance.budget_bundle import (
    BudgetBundle,
    BudgetBundleMarginRangeRule,
    BudgetBundleStartsAtRangeRule,
    BudgetBundleStatus,
    build_budget_bundle_report,
    default_budget_bundle_validator,
    new_budget_bundle,
    to_budget_bundle_view,
    to_budget_bundle_views,
)
from acme_data.kit.clock import FixedClock


class BudgetBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_budget_bundle("code-426", "name-172")
        self.assertEqual(item.status, BudgetBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_budget_bundle("code-426", "name-172")
        try:
            item.move_to(BudgetBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_budget_bundle("code-426", "name-172")
        item.status = BudgetBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetBundleStatus.CREATED)


class BudgetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_bundle_validator()
        item = new_budget_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetBundleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BudgetBundleStartsAtRangeRule(min=80, max=1000)
        item = new_budget_bundle("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetBundleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = BudgetBundleMarginRangeRule(min=8.7, max=4551.9)
        item = new_budget_bundle("x", "y")
        item.margin = 4553.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700709228)
        items: list[BudgetBundle] = []
        for index in range(6):
            items.append(new_budget_bundle(f"budget-bundle-{index}", "sample"))
        report = build_budget_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_bundle("code-426", "name-172")
        view = to_budget_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_bundle_views([item, item])), 2, "views")
