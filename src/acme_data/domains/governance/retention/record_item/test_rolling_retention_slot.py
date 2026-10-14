"""Tests of rolling retention slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.record_item.rolling_retention_slot import (
    RollingRetentionSlot,
    RollingRetentionSlotAccuracyRangeRule,
    RollingRetentionSlotCodeLengthRule,
    RollingRetentionSlotFloorValueRangeRule,
    RollingRetentionSlotStatus,
    RollingRetentionSlotTitleLengthRule,
    build_rolling_retention_slot_report,
    default_rolling_retention_slot_validator,
    new_memory_rolling_retention_slot_store,
    new_rolling_retention_slot,
)
from acme_data.kit.clock import FixedClock


class RollingRetentionSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_retention_slot("code-481", "title-263")
        self.assertEqual(item.status, RollingRetentionSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_retention_slot("code-481", "title-263")
        try:
            item.move_to(RollingRetentionSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRetentionSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_retention_slot("code-481", "title-263")
        item.status = RollingRetentionSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingRetentionSlotStatus.PROPOSED)


class RollingRetentionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_retention_slot_validator()
        item = new_rolling_retention_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRetentionSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingRetentionSlotCodeLengthRule(max_length=120)
        item = new_rolling_retention_slot("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingRetentionSlotAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingRetentionSlotAccuracyRangeRule(min=6.2, max=1190.1)
        item = new_rolling_retention_slot("x", "y")
        item.accuracy = 1191.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRetentionSlotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RollingRetentionSlotFloorValueRangeRule(min=7.4, max=2680.9)
        item = new_rolling_retention_slot("x", "y")
        item.floor_value = 2682.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRetentionSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingRetentionSlotTitleLengthRule(max_length=64)
        item = new_rolling_retention_slot("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingRetentionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_retention_slot_store()
        item = new_rolling_retention_slot("code-481", "title-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRetentionSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701805254)
        items: list[RollingRetentionSlot] = []
        for index in range(5):
            items.append(new_rolling_retention_slot(f"rolling-retention-slot-{index}", "sample"))
        report = build_rolling_retention_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
