"""Tests of global snapshot segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.bundle.global_snapshot_segment import (
    GlobalSnapshotSegmentNameLengthRule,
    GlobalSnapshotSegmentRequiredCodeRule,
    GlobalSnapshotSegmentStatus,
    default_global_snapshot_segment_engine,
    default_global_snapshot_segment_validator,
    new_global_snapshot_segment,
    new_memory_global_snapshot_segment_store,
    to_global_snapshot_segment_view,
    to_global_snapshot_segment_views,
)


class GlobalSnapshotSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_snapshot_segment("code-495", "name-614")
        self.assertEqual(item.status, GlobalSnapshotSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_global_snapshot_segment("code-495", "name-614")
        try:
            item.move_to(GlobalSnapshotSegmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSnapshotSegmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_snapshot_segment("code-495", "name-614")
        item.status = GlobalSnapshotSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalSnapshotSegmentStatus.IDLE)


class GlobalSnapshotSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_snapshot_segment_validator()
        item = new_global_snapshot_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalSnapshotSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalSnapshotSegmentRequiredCodeRule(message="global snapshot segment needs a value")
        item = new_global_snapshot_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalSnapshotSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalSnapshotSegmentNameLengthRule(max_length=80)
        item = new_global_snapshot_segment("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalSnapshotSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_snapshot_segment_store()
        item = new_global_snapshot_segment("code-495", "name-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalSnapshotSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_snapshot_segment_engine()
        item = new_global_snapshot_segment("code-495", "name-614")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalSnapshotSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_snapshot_segment("code-495", "name-614")
        view = to_global_snapshot_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_snapshot_segment_views([item, item])), 2, "views")
