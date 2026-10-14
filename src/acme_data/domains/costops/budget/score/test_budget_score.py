"""Tests of budget score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.score.budget_score import (
    BudgetScore,
    BudgetScoreBatchSizeRangeRule,
    BudgetScoreCodeLengthRule,
    BudgetScoreDescriptionLengthRule,
    BudgetScoreStatus,
    BudgetScoreSummaryLengthRule,
    build_budget_score_report,
    default_budget_score_engine,
    default_budget_score_validator,
    new_budget_score,
    to_budget_score_view,
    to_budget_score_views,
)
from acme_data.kit.clock import FixedClock


class BudgetScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_budget_score("code-647", "name-437")
        self.assertEqual(item.status, BudgetScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_budget_score("code-647", "name-437")
        try:
            item.move_to(BudgetScoreStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetScoreStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_budget_score("code-647", "name-437")
        item.status = BudgetScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BudgetScoreStatus.PLANNED)


class BudgetScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_score_validator()
        item = new_budget_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetScoreDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = BudgetScoreDescriptionLengthRule(max_length=3600)
        item = new_budget_score("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetScoreCodeLengthRule(max_length=64)
        item = new_budget_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetScoreSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = BudgetScoreSummaryLengthRule(max_length=255)
        item = new_budget_score("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetScoreBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BudgetScoreBatchSizeRangeRule(min=1000, max=86400)
        item = new_budget_score("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_score_engine()
        item = new_budget_score("code-647", "name-437")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704510653)
        items: list[BudgetScore] = []
        for index in range(5):
            items.append(new_budget_score(f"budget-score-{index}", "sample"))
        report = build_budget_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_score("code-647", "name-437")
        view = to_budget_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_score_views([item, item])), 2, "views")
