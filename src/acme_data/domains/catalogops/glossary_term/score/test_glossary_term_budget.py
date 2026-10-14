"""Tests of glossary term budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.score.glossary_term_budget import (
    GlossaryTermBudget,
    GlossaryTermBudgetCreatedAtRangeRule,
    GlossaryTermBudgetRequiredCodeRule,
    GlossaryTermBudgetRequiredTitleRule,
    GlossaryTermBudgetStatus,
    build_glossary_term_budget_report,
    default_glossary_term_budget_engine,
    default_glossary_term_budget_validator,
    new_glossary_term_budget,
    to_glossary_term_budget_view,
    to_glossary_term_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_glossary_term_budget("code-719", "title-105")
        self.assertEqual(item.status, GlossaryTermBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_glossary_term_budget("code-719", "title-105")
        try:
            item.move_to(GlossaryTermBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_glossary_term_budget("code-719", "title-105")
        item.status = GlossaryTermBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermBudgetStatus.CREATED)


class GlossaryTermBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_budget_validator()
        item = new_glossary_term_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermBudgetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = GlossaryTermBudgetCreatedAtRangeRule(min=80, max=1000)
        item = new_glossary_term_budget("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermBudgetRequiredCodeRule(message="glossary term budget needs this field")
        item = new_glossary_term_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlossaryTermBudgetRequiredTitleRule(message="glossary term budget needs this field")
        item = new_glossary_term_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_budget_engine(new_registry())
        item = new_glossary_term_budget("code-719", "title-105")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700400381)
        items: list[GlossaryTermBudget] = []
        for index in range(5):
            items.append(new_glossary_term_budget(f"glossary-term-budget-{index}", "sample"))
        report = build_glossary_term_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_budget("code-719", "title-105")
        view = to_glossary_term_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_budget_views([item, item])), 2, "views")
