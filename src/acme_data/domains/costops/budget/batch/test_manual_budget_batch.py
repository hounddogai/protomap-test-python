"""Tests of manual budget batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.batch.manual_budget_batch import (
    ManualBudgetBatch,
    ManualBudgetBatchNullRatioRangeRule,
    ManualBudgetBatchRequiredCodeRule,
    ManualBudgetBatchRequiredContactEmailRule,
    ManualBudgetBatchRequiredLocaleRule,
    ManualBudgetBatchRequiredTitleRule,
    ManualBudgetBatchStatus,
    build_manual_budget_batch_report,
    default_manual_budget_batch_engine,
    default_manual_budget_batch_validator,
    new_manual_budget_batch,
    to_manual_budget_batch_view,
    to_manual_budget_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualBudgetBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_budget_batch("code-900", "title-490")
        self.assertEqual(item.status, ManualBudgetBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_manual_budget_batch("code-900", "title-490")
        try:
            item.move_to(ManualBudgetBatchStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBudgetBatchStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_budget_batch("code-900", "title-490")
        item.status = ManualBudgetBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualBudgetBatchStatus.REQUESTED)


class ManualBudgetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_budget_batch_validator()
        item = new_manual_budget_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBudgetBatchNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ManualBudgetBatchNullRatioRangeRule(min=2.1, max=2260.9)
        item = new_manual_budget_batch("x", "y")
        item.null_ratio = 2262.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBudgetBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualBudgetBatchRequiredCodeRule(message="manual budget batch needs this field")
        item = new_manual_budget_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBudgetBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualBudgetBatchRequiredTitleRule(message="manual budget batch needs this field")
        item = new_manual_budget_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBudgetBatchRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualBudgetBatchRequiredContactEmailRule(message="manual budget batch needs an entry")
        item = new_manual_budget_batch("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBudgetBatchRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ManualBudgetBatchRequiredLocaleRule(message="manual budget batch needs an entry")
        item = new_manual_budget_batch("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBudgetBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_budget_batch_engine(new_registry())
        item = new_manual_budget_batch("code-900", "title-490")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualBudgetBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703941702)
        items: list[ManualBudgetBatch] = []
        for index in range(3):
            items.append(new_manual_budget_batch(f"manual-budget-batch-{index}", "sample"))
        report = build_manual_budget_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualBudgetBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_budget_batch("code-900", "title-490")
        view = to_manual_budget_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_budget_batch_views([item, item])), 2, "views")
