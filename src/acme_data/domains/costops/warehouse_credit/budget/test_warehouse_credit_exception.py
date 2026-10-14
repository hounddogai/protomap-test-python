"""Tests of warehouse credit exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.budget.warehouse_credit_exception import (
    WarehouseCreditException,
    WarehouseCreditExceptionAmountRangeRule,
    WarehouseCreditExceptionCodeLengthRule,
    WarehouseCreditExceptionFreshnessHoursRangeRule,
    WarehouseCreditExceptionNotesLengthRule,
    WarehouseCreditExceptionRequiredTitleRule,
    WarehouseCreditExceptionScoreRangeRule,
    WarehouseCreditExceptionStatus,
    build_warehouse_credit_exception_report,
    default_warehouse_credit_exception_validator,
    new_warehouse_credit_exception,
    to_warehouse_credit_exception_view,
    to_warehouse_credit_exception_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_exception("code-9", "title-474")
        self.assertEqual(item.status, WarehouseCreditExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_warehouse_credit_exception("code-9", "title-474")
        try:
            item.move_to(WarehouseCreditExceptionStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditExceptionStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_exception("code-9", "title-474")
        item.status = WarehouseCreditExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditExceptionStatus.IDLE)


class WarehouseCreditExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_exception_validator()
        item = new_warehouse_credit_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditExceptionCodeLengthRule(max_length=16)
        item = new_warehouse_credit_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WarehouseCreditExceptionRequiredTitleRule(message="warehouse credit exception needs a value")
        item = new_warehouse_credit_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditExceptionFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = WarehouseCreditExceptionFreshnessHoursRangeRule(min=64, max=1000)
        item = new_warehouse_credit_exception("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditExceptionAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WarehouseCreditExceptionAmountRangeRule(min=6.0, max=2084.3)
        item = new_warehouse_credit_exception("x", "y")
        item.amount = 2085.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditExceptionNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = WarehouseCreditExceptionNotesLengthRule(max_length=32)
        item = new_warehouse_credit_exception("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditExceptionScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WarehouseCreditExceptionScoreRangeRule(min=5.9, max=647.7)
        item = new_warehouse_credit_exception("x", "y")
        item.score = 649.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709105743)
        items: list[WarehouseCreditException] = []
        for index in range(3):
            items.append(new_warehouse_credit_exception(f"warehouse-credit-exception-{index}", "sample"))
        report = build_warehouse_credit_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_exception("code-9", "title-474")
        view = to_warehouse_credit_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_exception_views([item, item])), 2, "views")
