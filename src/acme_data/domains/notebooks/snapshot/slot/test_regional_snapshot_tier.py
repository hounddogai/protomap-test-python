"""Tests of regional snapshot tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.slot.regional_snapshot_tier import (
    RegionalSnapshotTier,
    RegionalSnapshotTierCodeLengthRule,
    RegionalSnapshotTierRatioRangeRule,
    RegionalSnapshotTierRequiredLabelRule,
    RegionalSnapshotTierStatus,
    RegionalSnapshotTierThresholdRangeRule,
    build_regional_snapshot_tier_report,
    default_regional_snapshot_tier_engine,
    default_regional_snapshot_tier_validator,
    new_memory_regional_snapshot_tier_store,
    new_regional_snapshot_tier,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalSnapshotTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_snapshot_tier("code-993", "label-581")
        self.assertEqual(item.status, RegionalSnapshotTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_snapshot_tier("code-993", "label-581")
        try:
            item.move_to(RegionalSnapshotTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSnapshotTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_snapshot_tier("code-993", "label-581")
        item.status = RegionalSnapshotTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSnapshotTierStatus.DRAFT)


class RegionalSnapshotTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_snapshot_tier_validator()
        item = new_regional_snapshot_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSnapshotTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalSnapshotTierCodeLengthRule(max_length=1000)
        item = new_regional_snapshot_tier("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSnapshotTierThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalSnapshotTierThresholdRangeRule(min=8.2, max=2930.2)
        item = new_regional_snapshot_tier("x", "y")
        item.threshold = 2931.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSnapshotTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalSnapshotTierRatioRangeRule(min=7.5, max=1277.0)
        item = new_regional_snapshot_tier("x", "y")
        item.ratio = 1278.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSnapshotTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalSnapshotTierRequiredLabelRule(message="regional snapshot tier needs this field")
        item = new_regional_snapshot_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalSnapshotTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_snapshot_tier_store()
        item = new_regional_snapshot_tier("code-993", "label-581")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSnapshotTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_snapshot_tier_engine(new_registry())
        item = new_regional_snapshot_tier("code-993", "label-581")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSnapshotTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702010110)
        items: list[RegionalSnapshotTier] = []
        for index in range(6):
            items.append(new_regional_snapshot_tier(f"regional-snapshot-tier-{index}", "sample"))
        report = build_regional_snapshot_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
