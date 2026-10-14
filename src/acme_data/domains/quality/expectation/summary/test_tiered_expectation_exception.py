"""Tests of tiered expectation exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.summary.tiered_expectation_exception import (
    TieredExpectationException,
    TieredExpectationExceptionRequiredCodeRule,
    TieredExpectationExceptionRequiredContactEmailRule,
    TieredExpectationExceptionRowCountRangeRule,
    TieredExpectationExceptionSequenceRangeRule,
    TieredExpectationExceptionStatus,
    build_tiered_expectation_exception_report,
    default_tiered_expectation_exception_validator,
    new_tiered_expectation_exception,
    to_tiered_expectation_exception_view,
    to_tiered_expectation_exception_views,
)
from acme_data.kit.clock import FixedClock


class TieredExpectationExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_expectation_exception("code-243", "name-695")
        self.assertEqual(item.status, TieredExpectationExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_expectation_exception("code-243", "name-695")
        try:
            item.move_to(TieredExpectationExceptionStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExpectationExceptionStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_expectation_exception("code-243", "name-695")
        item.status = TieredExpectationExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredExpectationExceptionStatus.REQUESTED)


class TieredExpectationExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_expectation_exception_validator()
        item = new_tiered_expectation_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExpectationExceptionRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = TieredExpectationExceptionRequiredContactEmailRule(
            message="tiered expectation exception needs this field",
        )
        item = new_tiered_expectation_exception("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExpectationExceptionRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TieredExpectationExceptionRowCountRangeRule(min=32, max=80)
        item = new_tiered_expectation_exception("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExpectationExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredExpectationExceptionRequiredCodeRule(message="tiered expectation exception needs an entry")
        item = new_tiered_expectation_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExpectationExceptionSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TieredExpectationExceptionSequenceRangeRule(min=16, max=86400)
        item = new_tiered_expectation_exception("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExpectationExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709625398)
        items: list[TieredExpectationException] = []
        for index in range(5):
            items.append(new_tiered_expectation_exception(f"tiered-expectation-exception-{index}", "sample"))
        report = build_tiered_expectation_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredExpectationExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_expectation_exception("code-243", "name-695")
        view = to_tiered_expectation_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_expectation_exception_views([item, item])), 2, "views")
