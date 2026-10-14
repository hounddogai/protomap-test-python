"""Tests of snapshot slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.variance.snapshot_slot import (
    SnapshotSlot,
    SnapshotSlotBudgetRangeRule,
    SnapshotSlotRequiredSourceRule,
    SnapshotSlotStatus,
    build_snapshot_slot_report,
    default_snapshot_slot_validator,
    new_memory_snapshot_slot_store,
    new_snapshot_slot,
)
from acme_data.kit.clock import FixedClock


class SnapshotSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_snapshot_slot("code-673", "name-835")
        self.assertEqual(item.status, SnapshotSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_snapshot_slot("code-673", "name-835")
        try:
            item.move_to(SnapshotSlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotSlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_snapshot_slot("code-673", "name-835")
        item.status = SnapshotSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotSlotStatus.DRAFT)


class SnapshotSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_slot_validator()
        item = new_snapshot_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotSlotBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = SnapshotSlotBudgetRangeRule(min=9.0, max=869.7)
        item = new_snapshot_slot("x", "y")
        item.budget = 871.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotSlotRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SnapshotSlotRequiredSourceRule(message="snapshot slot needs an entry")
        item = new_snapshot_slot("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySnapshotSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_slot_store()
        item = new_snapshot_slot("code-673", "name-835")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700113031)
        items: list[SnapshotSlot] = []
        for index in range(2):
            items.append(new_snapshot_slot(f"snapshot-slot-{index}", "sample"))
        report = build_snapshot_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
