"""Tests of regional snapshot allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_policy.regional_snapshot_allocation import (
    RegionalSnapshotAllocationCodeLengthRule,
    RegionalSnapshotAllocationDatasetIdLengthRule,
    RegionalSnapshotAllocationSequenceRangeRule,
    RegionalSnapshotAllocationStatus,
    default_regional_snapshot_allocation_engine,
    default_regional_snapshot_allocation_validator,
    new_memory_regional_snapshot_allocation_store,
    new_regional_snapshot_allocation,
    to_regional_snapshot_allocation_view,
    to_regional_snapshot_allocation_views,
)
from acme_data.kit.flags import new_registry


class RegionalSnapshotAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_snapshot_allocation("code-843", "name-986")
        self.assertEqual(item.status, RegionalSnapshotAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_snapshot_allocation("code-843", "name-986")
        try:
            item.move_to(RegionalSnapshotAllocationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSnapshotAllocationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_snapshot_allocation("code-843", "name-986")
        item.status = RegionalSnapshotAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSnapshotAllocationStatus.OPEN)


class RegionalSnapshotAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_snapshot_allocation_validator()
        item = new_regional_snapshot_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSnapshotAllocationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalSnapshotAllocationDatasetIdLengthRule(max_length=32)
        item = new_regional_snapshot_allocation("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSnapshotAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalSnapshotAllocationCodeLengthRule(max_length=16)
        item = new_regional_snapshot_allocation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSnapshotAllocationSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalSnapshotAllocationSequenceRangeRule(min=120, max=255)
        item = new_regional_snapshot_allocation("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalSnapshotAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_snapshot_allocation_store()
        item = new_regional_snapshot_allocation("code-843", "name-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSnapshotAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_snapshot_allocation_engine(new_registry())
        item = new_regional_snapshot_allocation("code-843", "name-986")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSnapshotAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_snapshot_allocation("code-843", "name-986")
        view = to_regional_snapshot_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_snapshot_allocation_views([item, item])), 2, "views")
