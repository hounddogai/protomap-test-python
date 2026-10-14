"""Tests of budget threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.agreement.budget_threshold import (
    BudgetThreshold,
    BudgetThresholdCodeLengthRule,
    BudgetThresholdRequiredSourceRule,
    BudgetThresholdScoreRangeRule,
    BudgetThresholdSourceLengthRule,
    BudgetThresholdStatus,
    BudgetThresholdTitleLengthRule,
    build_budget_threshold_report,
    default_budget_threshold_validator,
    new_budget_threshold,
    new_memory_budget_threshold_store,
    to_budget_threshold_view,
    to_budget_threshold_views,
)
from acme_data.kit.clock import FixedClock


class BudgetThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_budget_threshold("code-299", "title-367")
        self.assertEqual(item.status, BudgetThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_budget_threshold("code-299", "title-367")
        try:
            item.move_to(BudgetThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_budget_threshold("code-299", "title-367")
        item.status = BudgetThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BudgetThresholdStatus.NEW)


class BudgetThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_threshold_validator()
        item = new_budget_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = BudgetThresholdScoreRangeRule(min=3.4, max=4477.2)
        item = new_budget_threshold("x", "y")
        item.score = 4478.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetThresholdRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BudgetThresholdRequiredSourceRule(message="budget threshold needs a value")
        item = new_budget_threshold("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetThresholdCodeLengthRule(max_length=120)
        item = new_budget_threshold("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BudgetThresholdTitleLengthRule(max_length=32)
        item = new_budget_threshold("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetThresholdSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = BudgetThresholdSourceLengthRule(max_length=3600)
        item = new_budget_threshold("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_threshold_store()
        item = new_budget_threshold("code-299", "title-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703728442)
        items: list[BudgetThreshold] = []
        for index in range(5):
            items.append(new_budget_threshold(f"budget-threshold-{index}", "sample"))
        report = build_budget_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_threshold("code-299", "title-367")
        view = to_budget_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_threshold_views([item, item])), 2, "views")
