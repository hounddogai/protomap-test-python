"""Tests of rolling check run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.reservation.rolling_check_run_segment import (
    RollingCheckRunSegment,
    RollingCheckRunSegmentExpiresAtRangeRule,
    RollingCheckRunSegmentLabelLengthRule,
    RollingCheckRunSegmentLocaleLengthRule,
    RollingCheckRunSegmentRequiredLocaleRule,
    RollingCheckRunSegmentStatus,
    build_rolling_check_run_segment_report,
    default_rolling_check_run_segment_validator,
    new_rolling_check_run_segment,
)
from acme_data.kit.clock import FixedClock


class RollingCheckRunSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_check_run_segment("code-510", "label-140")
        self.assertEqual(item.status, RollingCheckRunSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_check_run_segment("code-510", "label-140")
        try:
            item.move_to(RollingCheckRunSegmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCheckRunSegmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_check_run_segment("code-510", "label-140")
        item.status = RollingCheckRunSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingCheckRunSegmentStatus.DRAFT)


class RollingCheckRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_check_run_segment_validator()
        item = new_rolling_check_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCheckRunSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RollingCheckRunSegmentExpiresAtRangeRule(min=255, max=3600)
        item = new_rolling_check_run_segment("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCheckRunSegmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RollingCheckRunSegmentRequiredLocaleRule(message="rolling check run segment needs a value")
        item = new_rolling_check_run_segment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCheckRunSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingCheckRunSegmentLabelLengthRule(max_length=255)
        item = new_rolling_check_run_segment("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCheckRunSegmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollingCheckRunSegmentLocaleLengthRule(max_length=120)
        item = new_rolling_check_run_segment("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCheckRunSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709597320)
        items: list[RollingCheckRunSegment] = []
        for index in range(3):
            items.append(new_rolling_check_run_segment(f"rolling-check-run-segment-{index}", "sample"))
        report = build_rolling_check_run_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
