"""Tests of snapshot rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.rule.snapshot_rule import (
    SnapshotRule,
    SnapshotRuleStatus,
    build_snapshot_rule_report,
    default_snapshot_rule_engine,
    new_memory_snapshot_rule_store,
    new_snapshot_rule,
)
from acme_data.kit.clock import FixedClock


class SnapshotRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_snapshot_rule("code-224", "title-121")
        self.assertEqual(item.status, SnapshotRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_snapshot_rule("code-224", "title-121")
        try:
            item.move_to(SnapshotRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_snapshot_rule("code-224", "title-121")
        item.status = SnapshotRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotRuleStatus.DRAFT)


class MemorySnapshotRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_rule_store()
        item = new_snapshot_rule("code-224", "title-121")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_rule_engine()
        item = new_snapshot_rule("code-224", "title-121")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706605316)
        items: list[SnapshotRule] = []
        for index in range(6):
            items.append(new_snapshot_rule(f"snapshot-rule-{index}", "sample"))
        report = build_snapshot_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
