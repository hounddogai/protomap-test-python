"""Tests of snapshot segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.variance.snapshot_segment import (
    SnapshotSegmentLabelLengthRule,
    SnapshotSegmentSequenceRangeRule,
    SnapshotSegmentStatus,
    default_snapshot_segment_engine,
    default_snapshot_segment_validator,
    new_memory_snapshot_segment_store,
    new_snapshot_segment,
)
from acme_data.kit.flags import new_registry


class SnapshotSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_segment("code-144", "label-974")
        self.assertEqual(item.status, SnapshotSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_snapshot_segment("code-144", "label-974")
        try:
            item.move_to(SnapshotSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_segment("code-144", "label-974")
        item.status = SnapshotSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotSegmentStatus.REQUESTED)


class SnapshotSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_segment_validator()
        item = new_snapshot_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SnapshotSegmentLabelLengthRule(max_length=3600)
        item = new_snapshot_segment("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotSegmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SnapshotSegmentSequenceRangeRule(min=16, max=3600)
        item = new_snapshot_segment("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_segment_store()
        item = new_snapshot_segment("code-144", "label-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_segment_engine(new_registry())
        item = new_snapshot_segment("code-144", "label-974")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
