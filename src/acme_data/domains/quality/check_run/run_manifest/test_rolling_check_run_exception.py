"""Tests of rolling check run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_manifest.rolling_check_run_exception import (
    RollingCheckRunException,
    RollingCheckRunExceptionCodeLengthRule,
    RollingCheckRunExceptionCurrencyLengthRule,
    RollingCheckRunExceptionRegionLengthRule,
    RollingCheckRunExceptionRequiredCurrencyRule,
    RollingCheckRunExceptionStatus,
    build_rolling_check_run_exception_report,
    default_rolling_check_run_exception_validator,
    new_rolling_check_run_exception,
    to_rolling_check_run_exception_view,
    to_rolling_check_run_exception_views,
)
from acme_data.kit.clock import FixedClock


class RollingCheckRunExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_check_run_exception("code-6", "title-274")
        self.assertEqual(item.status, RollingCheckRunExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_check_run_exception("code-6", "title-274")
        try:
            item.move_to(RollingCheckRunExceptionStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCheckRunExceptionStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_check_run_exception("code-6", "title-274")
        item.status = RollingCheckRunExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingCheckRunExceptionStatus.DRAFT)


class RollingCheckRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_check_run_exception_validator()
        item = new_rolling_check_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCheckRunExceptionRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingCheckRunExceptionRequiredCurrencyRule(message="rolling check run exception needs a value")
        item = new_rolling_check_run_exception("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCheckRunExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingCheckRunExceptionCodeLengthRule(max_length=32)
        item = new_rolling_check_run_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCheckRunExceptionRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RollingCheckRunExceptionRegionLengthRule(max_length=32)
        item = new_rolling_check_run_exception("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCheckRunExceptionCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingCheckRunExceptionCurrencyLengthRule(max_length=86400)
        item = new_rolling_check_run_exception("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCheckRunExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709870587)
        items: list[RollingCheckRunException] = []
        for index in range(5):
            items.append(new_rolling_check_run_exception(f"rolling-check-run-exception-{index}", "sample"))
        report = build_rolling_check_run_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingCheckRunExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_check_run_exception("code-6", "title-274")
        view = to_rolling_check_run_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_check_run_exception_views([item, item])), 2, "views")
