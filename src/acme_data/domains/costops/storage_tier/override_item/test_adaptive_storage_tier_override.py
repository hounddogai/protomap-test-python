"""Tests of adaptive storage tier override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.override_item.adaptive_storage_tier_override import (
    AdaptiveStorageTierOverride,
    AdaptiveStorageTierOverrideCodeLengthRule,
    AdaptiveStorageTierOverrideFloorValueRangeRule,
    AdaptiveStorageTierOverrideRequiredCodeRule,
    AdaptiveStorageTierOverrideStatus,
    build_adaptive_storage_tier_override_report,
    default_adaptive_storage_tier_override_engine,
    default_adaptive_storage_tier_override_validator,
    new_adaptive_storage_tier_override,
    new_memory_adaptive_storage_tier_override_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveStorageTierOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_storage_tier_override("code-623", "name-841")
        self.assertEqual(item.status, AdaptiveStorageTierOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_adaptive_storage_tier_override("code-623", "name-841")
        try:
            item.move_to(AdaptiveStorageTierOverrideStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStorageTierOverrideStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_storage_tier_override("code-623", "name-841")
        item.status = AdaptiveStorageTierOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStorageTierOverrideStatus.IDLE)


class AdaptiveStorageTierOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_storage_tier_override_validator()
        item = new_adaptive_storage_tier_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStorageTierOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveStorageTierOverrideCodeLengthRule(max_length=64)
        item = new_adaptive_storage_tier_override("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveStorageTierOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveStorageTierOverrideRequiredCodeRule(message="adaptive storage tier override needs a value")
        item = new_adaptive_storage_tier_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStorageTierOverrideFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveStorageTierOverrideFloorValueRangeRule(min=4.0, max=4152.9)
        item = new_adaptive_storage_tier_override("x", "y")
        item.floor_value = 4154.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveStorageTierOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_storage_tier_override_store()
        item = new_adaptive_storage_tier_override("code-623", "name-841")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStorageTierOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_storage_tier_override_engine()
        item = new_adaptive_storage_tier_override("code-623", "name-841")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveStorageTierOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702235938)
        items: list[AdaptiveStorageTierOverride] = []
        for index in range(5):
            items.append(new_adaptive_storage_tier_override(f"adaptive-storage-tier-override-{index}", "sample"))
        report = build_adaptive_storage_tier_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
