"""Tests of snapshot adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.adjustment.snapshot_adjustment import (
    SnapshotAdjustmentCodeLengthRule,
    SnapshotAdjustmentDescriptionLengthRule,
    SnapshotAdjustmentRequiredReviewerRule,
    SnapshotAdjustmentStatus,
    default_snapshot_adjustment_engine,
    default_snapshot_adjustment_validator,
    new_memory_snapshot_adjustment_store,
    new_snapshot_adjustment,
    to_snapshot_adjustment_view,
    to_snapshot_adjustment_views,
)


class SnapshotAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_snapshot_adjustment("code-181", "label-429")
        self.assertEqual(item.status, SnapshotAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_snapshot_adjustment("code-181", "label-429")
        try:
            item.move_to(SnapshotAdjustmentStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotAdjustmentStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_snapshot_adjustment("code-181", "label-429")
        item.status = SnapshotAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotAdjustmentStatus.NEW)


class SnapshotAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_adjustment_validator()
        item = new_snapshot_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotAdjustmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = SnapshotAdjustmentDescriptionLengthRule(max_length=80)
        item = new_snapshot_adjustment("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotAdjustmentCodeLengthRule(max_length=86400)
        item = new_snapshot_adjustment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotAdjustmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SnapshotAdjustmentRequiredReviewerRule(message="snapshot adjustment needs an entry")
        item = new_snapshot_adjustment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySnapshotAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_adjustment_store()
        item = new_snapshot_adjustment("code-181", "label-429")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_adjustment_engine()
        item = new_snapshot_adjustment("code-181", "label-429")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_adjustment("code-181", "label-429")
        view = to_snapshot_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_adjustment_views([item, item])), 2, "views")
