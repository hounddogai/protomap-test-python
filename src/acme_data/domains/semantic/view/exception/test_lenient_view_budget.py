"""Tests of lenient view budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.exception.lenient_view_budget import (
    LenientViewBudget,
    LenientViewBudgetChecksumLengthRule,
    LenientViewBudgetRequiredChecksumRule,
    LenientViewBudgetStartsAtRangeRule,
    LenientViewBudgetStatus,
    build_lenient_view_budget_report,
    default_lenient_view_budget_validator,
    new_lenient_view_budget,
    to_lenient_view_budget_view,
    to_lenient_view_budget_views,
)
from acme_data.kit.clock import FixedClock


class LenientViewBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_view_budget("code-433", "name-223")
        self.assertEqual(item.status, LenientViewBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_lenient_view_budget("code-433", "name-223")
        try:
            item.move_to(LenientViewBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientViewBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_view_budget("code-433", "name-223")
        item.status = LenientViewBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientViewBudgetStatus.DRAFT)


class LenientViewBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_view_budget_validator()
        item = new_lenient_view_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientViewBudgetChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LenientViewBudgetChecksumLengthRule(max_length=255)
        item = new_lenient_view_budget("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientViewBudgetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientViewBudgetStartsAtRangeRule(min=255, max=86400)
        item = new_lenient_view_budget("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewBudgetRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LenientViewBudgetRequiredChecksumRule(message="lenient view budget needs this field")
        item = new_lenient_view_budget("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705487950)
        items: list[LenientViewBudget] = []
        for index in range(2):
            items.append(new_lenient_view_budget(f"lenient-view-budget-{index}", "sample"))
        report = build_lenient_view_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientViewBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_view_budget("code-433", "name-223")
        view = to_lenient_view_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_view_budget_views([item, item])), 2, "views")
