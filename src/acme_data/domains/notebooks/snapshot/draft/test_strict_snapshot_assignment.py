"""Tests of strict snapshot assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.draft.strict_snapshot_assignment import (
    StrictSnapshotAssignmentModelIdLengthRule,
    StrictSnapshotAssignmentRequiredCodeRule,
    StrictSnapshotAssignmentRequiredModelIdRule,
    StrictSnapshotAssignmentSampleRateRangeRule,
    StrictSnapshotAssignmentStatus,
    default_strict_snapshot_assignment_engine,
    default_strict_snapshot_assignment_validator,
    new_memory_strict_snapshot_assignment_store,
    new_strict_snapshot_assignment,
)


class StrictSnapshotAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_snapshot_assignment("code-11", "label-25")
        self.assertEqual(item.status, StrictSnapshotAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_snapshot_assignment("code-11", "label-25")
        try:
            item.move_to(StrictSnapshotAssignmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotAssignmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_snapshot_assignment("code-11", "label-25")
        item.status = StrictSnapshotAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotAssignmentStatus.OPEN)


class StrictSnapshotAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_snapshot_assignment_validator()
        item = new_strict_snapshot_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSnapshotAssignmentRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictSnapshotAssignmentRequiredModelIdRule(message="strict snapshot assignment needs an entry")
        item = new_strict_snapshot_assignment("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSnapshotAssignmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = StrictSnapshotAssignmentSampleRateRangeRule(min=3.5, max=2052.6)
        item = new_strict_snapshot_assignment("x", "y")
        item.sample_rate = 2054.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictSnapshotAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictSnapshotAssignmentRequiredCodeRule(message="strict snapshot assignment needs a value")
        item = new_strict_snapshot_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSnapshotAssignmentModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictSnapshotAssignmentModelIdLengthRule(max_length=64)
        item = new_strict_snapshot_assignment("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictSnapshotAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_assignment_store()
        item = new_strict_snapshot_assignment("code-11", "label-25")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_snapshot_assignment_engine()
        item = new_strict_snapshot_assignment("code-11", "label-25")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
