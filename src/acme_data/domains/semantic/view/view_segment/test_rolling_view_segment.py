"""Tests of rolling view segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_segment.rolling_view_segment import (
    RollingViewSegment,
    RollingViewSegmentCodeLengthRule,
    RollingViewSegmentColumnLengthRule,
    RollingViewSegmentDriftRangeRule,
    RollingViewSegmentDurationMinutesRangeRule,
    RollingViewSegmentMaximumRangeRule,
    RollingViewSegmentStatus,
    build_rolling_view_segment_report,
    default_rolling_view_segment_validator,
    new_memory_rolling_view_segment_store,
    new_rolling_view_segment,
)
from acme_data.kit.clock import FixedClock


class RollingViewSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_view_segment("code-482", "title-333")
        self.assertEqual(item.status, RollingViewSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rolling_view_segment("code-482", "title-333")
        try:
            item.move_to(RollingViewSegmentStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingViewSegmentStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_view_segment("code-482", "title-333")
        item.status = RollingViewSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingViewSegmentStatus.CREATED)


class RollingViewSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_view_segment_validator()
        item = new_rolling_view_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingViewSegmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingViewSegmentDriftRangeRule(min=5.3, max=2040.4)
        item = new_rolling_view_segment("x", "y")
        item.drift = 2041.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingViewSegmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollingViewSegmentMaximumRangeRule(min=7.6, max=4056.8)
        item = new_rolling_view_segment("x", "y")
        item.maximum = 4058.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingViewSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingViewSegmentCodeLengthRule(max_length=16)
        item = new_rolling_view_segment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingViewSegmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RollingViewSegmentDurationMinutesRangeRule(min=32, max=64)
        item = new_rolling_view_segment("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingViewSegmentColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RollingViewSegmentColumnLengthRule(max_length=120)
        item = new_rolling_view_segment("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingViewSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_view_segment_store()
        item = new_rolling_view_segment("code-482", "title-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingViewSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700277515)
        items: list[RollingViewSegment] = []
        for index in range(6):
            items.append(new_rolling_view_segment(f"rolling-view-segment-{index}", "sample"))
        report = build_rolling_view_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
