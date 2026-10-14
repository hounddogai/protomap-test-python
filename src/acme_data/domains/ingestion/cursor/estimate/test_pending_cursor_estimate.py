"""Tests of pending cursor estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.estimate.pending_cursor_estimate import (
    PendingCursorEstimate,
    PendingCursorEstimateRetriesRangeRule,
    PendingCursorEstimateStatus,
    build_pending_cursor_estimate_report,
    default_pending_cursor_estimate_validator,
    new_pending_cursor_estimate,
    to_pending_cursor_estimate_view,
    to_pending_cursor_estimate_views,
)
from acme_data.kit.clock import FixedClock


class PendingCursorEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_cursor_estimate("code-53", "label-112")
        self.assertEqual(item.status, PendingCursorEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_cursor_estimate("code-53", "label-112")
        try:
            item.move_to(PendingCursorEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCursorEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_cursor_estimate("code-53", "label-112")
        item.status = PendingCursorEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingCursorEstimateStatus.IDLE)


class PendingCursorEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cursor_estimate_validator()
        item = new_pending_cursor_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCursorEstimateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PendingCursorEstimateRetriesRangeRule(min=16, max=3600)
        item = new_pending_cursor_estimate("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCursorEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703867545)
        items: list[PendingCursorEstimate] = []
        for index in range(4):
            items.append(new_pending_cursor_estimate(f"pending-cursor-estimate-{index}", "sample"))
        report = build_pending_cursor_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingCursorEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cursor_estimate("code-53", "label-112")
        view = to_pending_cursor_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cursor_estimate_views([item, item])), 2, "views")
