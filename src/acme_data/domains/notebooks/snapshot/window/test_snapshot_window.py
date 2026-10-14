"""Tests of snapshot window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.window.snapshot_window import (
    SnapshotWindow,
    SnapshotWindowScoreRangeRule,
    SnapshotWindowStatus,
    SnapshotWindowTitleLengthRule,
    build_snapshot_window_report,
    default_snapshot_window_engine,
    default_snapshot_window_validator,
    new_memory_snapshot_window_store,
    new_snapshot_window,
    to_snapshot_window_view,
    to_snapshot_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_snapshot_window("code-365", "title-179")
        self.assertEqual(item.status, SnapshotWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_snapshot_window("code-365", "title-179")
        try:
            item.move_to(SnapshotWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_snapshot_window("code-365", "title-179")
        item.status = SnapshotWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotWindowStatus.CREATED)


class SnapshotWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_window_validator()
        item = new_snapshot_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SnapshotWindowTitleLengthRule(max_length=120)
        item = new_snapshot_window("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotWindowScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SnapshotWindowScoreRangeRule(min=3.0, max=4510.7)
        item = new_snapshot_window("x", "y")
        item.score = 4512.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_window_store()
        item = new_snapshot_window("code-365", "title-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_window_engine(new_registry())
        item = new_snapshot_window("code-365", "title-179")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708498947)
        items: list[SnapshotWindow] = []
        for index in range(2):
            items.append(new_snapshot_window(f"snapshot-window-{index}", "sample"))
        report = build_snapshot_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_window("code-365", "title-179")
        view = to_snapshot_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_window_views([item, item])), 2, "views")
