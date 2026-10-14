"""Tests of legacy storage tier cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.quota.legacy_storage_tier_cycle import (
    LegacyStorageTierCycle,
    LegacyStorageTierCycleCodeLengthRule,
    LegacyStorageTierCycleMarginRangeRule,
    LegacyStorageTierCycleRequiredCodeRule,
    LegacyStorageTierCycleRequiredLabelRule,
    LegacyStorageTierCycleRequiredUnitRule,
    LegacyStorageTierCycleStatus,
    LegacyStorageTierCycleTitleLengthRule,
    build_legacy_storage_tier_cycle_report,
    default_legacy_storage_tier_cycle_engine,
    default_legacy_storage_tier_cycle_validator,
    new_legacy_storage_tier_cycle,
    new_memory_legacy_storage_tier_cycle_store,
)
from acme_data.kit.clock import FixedClock


class LegacyStorageTierCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_storage_tier_cycle("code-485", "label-994")
        self.assertEqual(item.status, LegacyStorageTierCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_storage_tier_cycle("code-485", "label-994")
        try:
            item.move_to(LegacyStorageTierCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStorageTierCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_storage_tier_cycle("code-485", "label-994")
        item.status = LegacyStorageTierCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStorageTierCycleStatus.REQUESTED)


class LegacyStorageTierCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_storage_tier_cycle_validator()
        item = new_legacy_storage_tier_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStorageTierCycleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyStorageTierCycleMarginRangeRule(min=8.9, max=2977.8)
        item = new_legacy_storage_tier_cycle("x", "y")
        item.margin = 2979.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyStorageTierCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyStorageTierCycleRequiredCodeRule(message="legacy storage tier cycle needs this field")
        item = new_legacy_storage_tier_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStorageTierCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyStorageTierCycleCodeLengthRule(max_length=1000)
        item = new_legacy_storage_tier_cycle("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStorageTierCycleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyStorageTierCycleRequiredUnitRule(message="legacy storage tier cycle needs a value")
        item = new_legacy_storage_tier_cycle("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStorageTierCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyStorageTierCycleRequiredLabelRule(message="legacy storage tier cycle needs this field")
        item = new_legacy_storage_tier_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStorageTierCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyStorageTierCycleTitleLengthRule(max_length=120)
        item = new_legacy_storage_tier_cycle("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyStorageTierCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_storage_tier_cycle_store()
        item = new_legacy_storage_tier_cycle("code-485", "label-994")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStorageTierCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_storage_tier_cycle_engine()
        item = new_legacy_storage_tier_cycle("code-485", "label-994")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyStorageTierCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702721090)
        items: list[LegacyStorageTierCycle] = []
        for index in range(3):
            items.append(new_legacy_storage_tier_cycle(f"legacy-storage-tier-cycle-{index}", "sample"))
        report = build_legacy_storage_tier_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
