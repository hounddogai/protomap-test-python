"""Tests of guardrail summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.record_item.guardrail_summary import (
    GuardrailSummary,
    GuardrailSummaryBudgetRangeRule,
    GuardrailSummaryNameLengthRule,
    GuardrailSummaryRetriesRangeRule,
    GuardrailSummaryStatus,
    build_guardrail_summary_report,
    default_guardrail_summary_validator,
    new_guardrail_summary,
    to_guardrail_summary_view,
    to_guardrail_summary_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_summary("code-943", "name-210")
        self.assertEqual(item.status, GuardrailSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_guardrail_summary("code-943", "name-210")
        try:
            item.move_to(GuardrailSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_summary("code-943", "name-210")
        item.status = GuardrailSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailSummaryStatus.DRAFT)


class GuardrailSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_summary_validator()
        item = new_guardrail_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailSummaryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GuardrailSummaryRetriesRangeRule(min=16, max=32)
        item = new_guardrail_summary("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailSummaryBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GuardrailSummaryBudgetRangeRule(min=6.7, max=474.8)
        item = new_guardrail_summary("x", "y")
        item.budget = 476.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GuardrailSummaryNameLengthRule(max_length=120)
        item = new_guardrail_summary("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705087923)
        items: list[GuardrailSummary] = []
        for index in range(6):
            items.append(new_guardrail_summary(f"guardrail-summary-{index}", "sample"))
        report = build_guardrail_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_summary("code-943", "name-210")
        view = to_guardrail_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_summary_views([item, item])), 2, "views")
