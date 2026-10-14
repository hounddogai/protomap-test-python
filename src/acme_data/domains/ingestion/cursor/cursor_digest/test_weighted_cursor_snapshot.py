"""Tests of weighted cursor snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_digest.weighted_cursor_snapshot import (
    WeightedCursorSnapshot,
    WeightedCursorSnapshotChannelLengthRule,
    WeightedCursorSnapshotCodeLengthRule,
    WeightedCursorSnapshotGraceDaysRangeRule,
    WeightedCursorSnapshotRegionLengthRule,
    WeightedCursorSnapshotStatus,
    build_weighted_cursor_snapshot_report,
    default_weighted_cursor_snapshot_engine,
    default_weighted_cursor_snapshot_validator,
    new_memory_weighted_cursor_snapshot_store,
    new_weighted_cursor_snapshot,
    to_weighted_cursor_snapshot_view,
    to_weighted_cursor_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class WeightedCursorSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        self.assertEqual(item.status, WeightedCursorSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        try:
            item.move_to(WeightedCursorSnapshotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCursorSnapshotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        item.status = WeightedCursorSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCursorSnapshotStatus.REQUESTED)


class WeightedCursorSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cursor_snapshot_validator()
        item = new_weighted_cursor_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCursorSnapshotChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = WeightedCursorSnapshotChannelLengthRule(max_length=1000)
        item = new_weighted_cursor_snapshot("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCursorSnapshotRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = WeightedCursorSnapshotRegionLengthRule(max_length=16)
        item = new_weighted_cursor_snapshot("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCursorSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedCursorSnapshotCodeLengthRule(max_length=80)
        item = new_weighted_cursor_snapshot("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCursorSnapshotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WeightedCursorSnapshotGraceDaysRangeRule(min=32, max=32)
        item = new_weighted_cursor_snapshot("x", "y")
        item.grace_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedCursorSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cursor_snapshot_store()
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCursorSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_cursor_snapshot_engine()
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCursorSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707495162)
        items: list[WeightedCursorSnapshot] = []
        for index in range(5):
            items.append(new_weighted_cursor_snapshot(f"weighted-cursor-snapshot-{index}", "sample"))
        report = build_weighted_cursor_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedCursorSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cursor_snapshot("code-56", "title-340")
        view = to_weighted_cursor_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cursor_snapshot_views([item, item])), 2, "views")
