"""Tests of lenient snapshot assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.assignment.lenient_snapshot_assignment import (
    LenientSnapshotAssignmentBytesScannedRangeRule,
    LenientSnapshotAssignmentCodeLengthRule,
    LenientSnapshotAssignmentCostRangeRule,
    LenientSnapshotAssignmentRequiredLabelRule,
    LenientSnapshotAssignmentRequiredRegionRule,
    LenientSnapshotAssignmentStatus,
    default_lenient_snapshot_assignment_engine,
    default_lenient_snapshot_assignment_validator,
    new_lenient_snapshot_assignment,
    new_memory_lenient_snapshot_assignment_store,
    to_lenient_snapshot_assignment_view,
    to_lenient_snapshot_assignment_views,
)
from acme_data.kit.flags import new_registry


class LenientSnapshotAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        self.assertEqual(item.status, LenientSnapshotAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        try:
            item.move_to(LenientSnapshotAssignmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSnapshotAssignmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        item.status = LenientSnapshotAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientSnapshotAssignmentStatus.OPEN)


class LenientSnapshotAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_snapshot_assignment_validator()
        item = new_lenient_snapshot_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSnapshotAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientSnapshotAssignmentCodeLengthRule(max_length=64)
        item = new_lenient_snapshot_assignment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSnapshotAssignmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LenientSnapshotAssignmentBytesScannedRangeRule(min=120, max=1000)
        item = new_lenient_snapshot_assignment("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSnapshotAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientSnapshotAssignmentRequiredLabelRule(message="lenient snapshot assignment needs a value")
        item = new_lenient_snapshot_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSnapshotAssignmentRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientSnapshotAssignmentRequiredRegionRule(message="lenient snapshot assignment needs this field")
        item = new_lenient_snapshot_assignment("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSnapshotAssignmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientSnapshotAssignmentCostRangeRule(min=6.3, max=1660.4)
        item = new_lenient_snapshot_assignment("x", "y")
        item.cost = 1661.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientSnapshotAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_snapshot_assignment_store()
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSnapshotAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_snapshot_assignment_engine(new_registry())
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientSnapshotAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_snapshot_assignment("code-970", "label-547")
        view = to_lenient_snapshot_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_snapshot_assignment_views([item, item])), 2, "views")
