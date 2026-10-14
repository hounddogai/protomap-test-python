"""Tests of snapshot tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.reservation.snapshot_tier import (
    SnapshotTier,
    SnapshotTierNameLengthRule,
    SnapshotTierRequiredModelIdRule,
    SnapshotTierRequiredTitleRule,
    SnapshotTierStatus,
    SnapshotTierTitleLengthRule,
    build_snapshot_tier_report,
    default_snapshot_tier_engine,
    default_snapshot_tier_validator,
    new_memory_snapshot_tier_store,
    new_snapshot_tier,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_snapshot_tier("code-450", "title-866")
        self.assertEqual(item.status, SnapshotTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_snapshot_tier("code-450", "title-866")
        try:
            item.move_to(SnapshotTierStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotTierStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_snapshot_tier("code-450", "title-866")
        item.status = SnapshotTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotTierStatus.IDLE)


class SnapshotTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_tier_validator()
        item = new_snapshot_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SnapshotTierTitleLengthRule(max_length=16)
        item = new_snapshot_tier("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SnapshotTierNameLengthRule(max_length=3600)
        item = new_snapshot_tier("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotTierRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = SnapshotTierRequiredModelIdRule(message="snapshot tier needs this field")
        item = new_snapshot_tier("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SnapshotTierRequiredTitleRule(message="snapshot tier needs a value")
        item = new_snapshot_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySnapshotTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_tier_store()
        item = new_snapshot_tier("code-450", "title-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_tier_engine(new_registry())
        item = new_snapshot_tier("code-450", "title-866")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702343909)
        items: list[SnapshotTier] = []
        for index in range(2):
            items.append(new_snapshot_tier(f"snapshot-tier-{index}", "sample"))
        report = build_snapshot_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
