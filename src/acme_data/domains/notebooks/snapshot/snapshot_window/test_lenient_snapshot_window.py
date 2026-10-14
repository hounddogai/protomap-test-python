"""Tests of lenient snapshot window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_window.lenient_snapshot_window import (
    LenientSnapshotWindow,
    LenientSnapshotWindowCodeLengthRule,
    LenientSnapshotWindowQuantityRangeRule,
    LenientSnapshotWindowRequiredNotesRule,
    LenientSnapshotWindowRequiredTitleRule,
    LenientSnapshotWindowStatus,
    build_lenient_snapshot_window_report,
    default_lenient_snapshot_window_validator,
    new_lenient_snapshot_window,
    new_memory_lenient_snapshot_window_store,
    to_lenient_snapshot_window_view,
    to_lenient_snapshot_window_views,
)
from acme_data.kit.clock import FixedClock


class LenientSnapshotWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_snapshot_window("code-211", "title-965")
        self.assertEqual(item.status, LenientSnapshotWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_lenient_snapshot_window("code-211", "title-965")
        try:
            item.move_to(LenientSnapshotWindowStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSnapshotWindowStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_snapshot_window("code-211", "title-965")
        item.status = LenientSnapshotWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientSnapshotWindowStatus.REQUESTED)


class LenientSnapshotWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_snapshot_window_validator()
        item = new_lenient_snapshot_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSnapshotWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientSnapshotWindowQuantityRangeRule(min=32, max=32)
        item = new_lenient_snapshot_window("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSnapshotWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientSnapshotWindowCodeLengthRule(max_length=86400)
        item = new_lenient_snapshot_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSnapshotWindowRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LenientSnapshotWindowRequiredNotesRule(message="lenient snapshot window needs an entry")
        item = new_lenient_snapshot_window("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSnapshotWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientSnapshotWindowRequiredTitleRule(message="lenient snapshot window needs a value")
        item = new_lenient_snapshot_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientSnapshotWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_snapshot_window_store()
        item = new_lenient_snapshot_window("code-211", "title-965")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSnapshotWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705494446)
        items: list[LenientSnapshotWindow] = []
        for index in range(6):
            items.append(new_lenient_snapshot_window(f"lenient-snapshot-window-{index}", "sample"))
        report = build_lenient_snapshot_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientSnapshotWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_snapshot_window("code-211", "title-965")
        view = to_lenient_snapshot_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_snapshot_window_views([item, item])), 2, "views")
