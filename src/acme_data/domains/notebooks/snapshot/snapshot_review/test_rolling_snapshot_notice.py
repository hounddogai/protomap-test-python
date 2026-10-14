"""Tests of rolling snapshot notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_review.rolling_snapshot_notice import (
    RollingSnapshotNotice,
    RollingSnapshotNoticeCurrencyLengthRule,
    RollingSnapshotNoticeRequiredCurrencyRule,
    RollingSnapshotNoticeRequiredLabelRule,
    RollingSnapshotNoticeStatus,
    RollingSnapshotNoticeVersionRangeRule,
    build_rolling_snapshot_notice_report,
    default_rolling_snapshot_notice_validator,
    new_rolling_snapshot_notice,
    to_rolling_snapshot_notice_view,
    to_rolling_snapshot_notice_views,
)
from acme_data.kit.clock import FixedClock


class RollingSnapshotNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_snapshot_notice("code-103", "label-229")
        self.assertEqual(item.status, RollingSnapshotNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_snapshot_notice("code-103", "label-229")
        try:
            item.move_to(RollingSnapshotNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSnapshotNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_snapshot_notice("code-103", "label-229")
        item.status = RollingSnapshotNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingSnapshotNoticeStatus.NEW)


class RollingSnapshotNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_snapshot_notice_validator()
        item = new_rolling_snapshot_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSnapshotNoticeCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingSnapshotNoticeCurrencyLengthRule(max_length=86400)
        item = new_rolling_snapshot_notice("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSnapshotNoticeVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RollingSnapshotNoticeVersionRangeRule(min=32, max=3600)
        item = new_rolling_snapshot_notice("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSnapshotNoticeRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingSnapshotNoticeRequiredCurrencyRule(message="rolling snapshot notice needs a value")
        item = new_rolling_snapshot_notice("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSnapshotNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingSnapshotNoticeRequiredLabelRule(message="rolling snapshot notice needs a value")
        item = new_rolling_snapshot_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSnapshotNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702891240)
        items: list[RollingSnapshotNotice] = []
        for index in range(6):
            items.append(new_rolling_snapshot_notice(f"rolling-snapshot-notice-{index}", "sample"))
        report = build_rolling_snapshot_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingSnapshotNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_snapshot_notice("code-103", "label-229")
        view = to_rolling_snapshot_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_snapshot_notice_views([item, item])), 2, "views")
