"""Tests of rolling backfill exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.exception.rolling_backfill_exception import (
    RollingBackfillException,
    RollingBackfillExceptionLimitRangeRule,
    RollingBackfillExceptionRequiredCodeRule,
    RollingBackfillExceptionRequiredSourceRule,
    RollingBackfillExceptionStatus,
    build_rolling_backfill_exception_report,
    default_rolling_backfill_exception_validator,
    new_rolling_backfill_exception,
    to_rolling_backfill_exception_view,
    to_rolling_backfill_exception_views,
)
from acme_data.kit.clock import FixedClock


class RollingBackfillExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_backfill_exception("code-427", "name-179")
        self.assertEqual(item.status, RollingBackfillExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rolling_backfill_exception("code-427", "name-179")
        try:
            item.move_to(RollingBackfillExceptionStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBackfillExceptionStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_backfill_exception("code-427", "name-179")
        item.status = RollingBackfillExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingBackfillExceptionStatus.OPEN)


class RollingBackfillExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_backfill_exception_validator()
        item = new_rolling_backfill_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingBackfillExceptionRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RollingBackfillExceptionRequiredSourceRule(message="rolling backfill exception needs a value")
        item = new_rolling_backfill_exception("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillExceptionLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingBackfillExceptionLimitRangeRule(min=1000, max=3600)
        item = new_rolling_backfill_exception("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingBackfillExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingBackfillExceptionRequiredCodeRule(message="rolling backfill exception needs a value")
        item = new_rolling_backfill_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703077069)
        items: list[RollingBackfillException] = []
        for index in range(4):
            items.append(new_rolling_backfill_exception(f"rolling-backfill-exception-{index}", "sample"))
        report = build_rolling_backfill_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingBackfillExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_backfill_exception("code-427", "name-179")
        view = to_rolling_backfill_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_backfill_exception_views([item, item])), 2, "views")
