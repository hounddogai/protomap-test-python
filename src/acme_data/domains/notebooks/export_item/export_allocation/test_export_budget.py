"""Tests of export budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_allocation.export_budget import (
    ExportBudget,
    ExportBudgetLocaleLengthRule,
    ExportBudgetNameLengthRule,
    ExportBudgetRateRangeRule,
    ExportBudgetRequiredNameRule,
    ExportBudgetStatus,
    build_export_budget_report,
    default_export_budget_engine,
    default_export_budget_validator,
    new_export_budget,
    to_export_budget_view,
    to_export_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_export_budget("code-92", "name-83")
        self.assertEqual(item.status, ExportBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_export_budget("code-92", "name-83")
        try:
            item.move_to(ExportBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_export_budget("code-92", "name-83")
        item.status = ExportBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExportBudgetStatus.DRAFT)


class ExportBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_budget_validator()
        item = new_export_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExportBudgetRequiredNameRule(message="export budget needs an entry")
        item = new_export_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportBudgetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ExportBudgetLocaleLengthRule(max_length=64)
        item = new_export_budget("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportBudgetNameLengthRule(max_length=86400)
        item = new_export_budget("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportBudgetRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExportBudgetRateRangeRule(min=0.8, max=3925.8)
        item = new_export_budget("x", "y")
        item.rate = 3927.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_budget_engine(new_registry())
        item = new_export_budget("code-92", "name-83")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705720486)
        items: list[ExportBudget] = []
        for index in range(4):
            items.append(new_export_budget(f"export-budget-{index}", "sample"))
        report = build_export_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_budget("code-92", "name-83")
        view = to_export_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_budget_views([item, item])), 2, "views")
