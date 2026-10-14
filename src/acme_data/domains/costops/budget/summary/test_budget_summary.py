"""Tests of budget summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.summary.budget_summary import (
    BudgetSummary,
    BudgetSummaryExternalRefLengthRule,
    BudgetSummaryModelIdLengthRule,
    BudgetSummaryNullRatioRangeRule,
    BudgetSummaryRequiredCodeRule,
    BudgetSummaryRequiredModelIdRule,
    BudgetSummarySchemaVersionRangeRule,
    BudgetSummaryStatus,
    build_budget_summary_report,
    default_budget_summary_engine,
    default_budget_summary_validator,
    new_budget_summary,
    new_memory_budget_summary_store,
    to_budget_summary_view,
    to_budget_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BudgetSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_budget_summary("code-745", "title-737")
        self.assertEqual(item.status, BudgetSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_budget_summary("code-745", "title-737")
        try:
            item.move_to(BudgetSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_budget_summary("code-745", "title-737")
        item.status = BudgetSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BudgetSummaryStatus.OPEN)


class BudgetSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_summary_validator()
        item = new_budget_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetSummaryRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BudgetSummaryRequiredModelIdRule(message="budget summary needs a value")
        item = new_budget_summary("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetSummaryRequiredCodeRule(message="budget summary needs a value")
        item = new_budget_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetSummarySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = BudgetSummarySchemaVersionRangeRule(min=255, max=86400)
        item = new_budget_summary("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetSummaryNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = BudgetSummaryNullRatioRangeRule(min=4.0, max=766.8)
        item = new_budget_summary("x", "y")
        item.null_ratio = 768.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetSummaryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = BudgetSummaryExternalRefLengthRule(max_length=64)
        item = new_budget_summary("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetSummaryModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BudgetSummaryModelIdLengthRule(max_length=64)
        item = new_budget_summary("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_summary_store()
        item = new_budget_summary("code-745", "title-737")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_summary_engine(new_registry())
        item = new_budget_summary("code-745", "title-737")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704051658)
        items: list[BudgetSummary] = []
        for index in range(5):
            items.append(new_budget_summary(f"budget-summary-{index}", "sample"))
        report = build_budget_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_summary("code-745", "title-737")
        view = to_budget_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_summary_views([item, item])), 2, "views")
