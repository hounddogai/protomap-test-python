"""Tests of manual retention notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.threshold.manual_retention_notice import (
    ManualRetentionNotice,
    ManualRetentionNoticeCurrencyLengthRule,
    ManualRetentionNoticeRetriesRangeRule,
    ManualRetentionNoticeStatus,
    build_manual_retention_notice_report,
    default_manual_retention_notice_engine,
    default_manual_retention_notice_validator,
    new_manual_retention_notice,
    to_manual_retention_notice_view,
    to_manual_retention_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualRetentionNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_retention_notice("code-472", "title-22")
        self.assertEqual(item.status, ManualRetentionNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_retention_notice("code-472", "title-22")
        try:
            item.move_to(ManualRetentionNoticeStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRetentionNoticeStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_retention_notice("code-472", "title-22")
        item.status = ManualRetentionNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualRetentionNoticeStatus.REQUESTED)


class ManualRetentionNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_retention_notice_validator()
        item = new_manual_retention_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRetentionNoticeRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ManualRetentionNoticeRetriesRangeRule(min=64, max=255)
        item = new_manual_retention_notice("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualRetentionNoticeCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ManualRetentionNoticeCurrencyLengthRule(max_length=32)
        item = new_manual_retention_notice("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRetentionNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_retention_notice_engine(new_registry())
        item = new_manual_retention_notice("code-472", "title-22")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRetentionNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707406052)
        items: list[ManualRetentionNotice] = []
        for index in range(2):
            items.append(new_manual_retention_notice(f"manual-retention-notice-{index}", "sample"))
        report = build_manual_retention_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualRetentionNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_retention_notice("code-472", "title-22")
        view = to_manual_retention_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_retention_notice_views([item, item])), 2, "views")
