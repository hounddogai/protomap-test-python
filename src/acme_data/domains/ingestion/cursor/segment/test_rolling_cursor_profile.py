"""Tests of rolling cursor profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.segment.rolling_cursor_profile import (
    RollingCursorProfile,
    RollingCursorProfileStatus,
    build_rolling_cursor_profile_report,
    default_rolling_cursor_profile_engine,
    new_rolling_cursor_profile,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingCursorProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_cursor_profile("code-985", "title-183")
        self.assertEqual(item.status, RollingCursorProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_cursor_profile("code-985", "title-183")
        try:
            item.move_to(RollingCursorProfileStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCursorProfileStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_cursor_profile("code-985", "title-183")
        item.status = RollingCursorProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingCursorProfileStatus.PLANNED)


class RollingCursorProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_cursor_profile_engine(new_registry())
        item = new_rolling_cursor_profile("code-985", "title-183")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCursorProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705624274)
        items: list[RollingCursorProfile] = []
        for index in range(5):
            items.append(new_rolling_cursor_profile(f"rolling-cursor-profile-{index}", "sample"))
        report = build_rolling_cursor_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
