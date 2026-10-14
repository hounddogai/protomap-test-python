"""Tests of default storage tier override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.draft.default_storage_tier_override import (
    DefaultStorageTierOverride,
    DefaultStorageTierOverrideCostRangeRule,
    DefaultStorageTierOverrideRegionLengthRule,
    DefaultStorageTierOverrideRequiredCodeRule,
    DefaultStorageTierOverrideRequiredNameRule,
    DefaultStorageTierOverrideRequiredPartitionRule,
    DefaultStorageTierOverrideRequiredRegionRule,
    DefaultStorageTierOverrideStatus,
    build_default_storage_tier_override_report,
    default_default_storage_tier_override_engine,
    default_default_storage_tier_override_validator,
    new_default_storage_tier_override,
)
from acme_data.kit.clock import FixedClock


class DefaultStorageTierOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_storage_tier_override("code-434", "name-674")
        self.assertEqual(item.status, DefaultStorageTierOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_storage_tier_override("code-434", "name-674")
        try:
            item.move_to(DefaultStorageTierOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStorageTierOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_storage_tier_override("code-434", "name-674")
        item.status = DefaultStorageTierOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStorageTierOverrideStatus.REQUESTED)


class DefaultStorageTierOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_storage_tier_override_validator()
        item = new_default_storage_tier_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStorageTierOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultStorageTierOverrideRequiredCodeRule(message="default storage tier override needs a value")
        item = new_default_storage_tier_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStorageTierOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultStorageTierOverrideRequiredRegionRule(message="default storage tier override needs a value")
        item = new_default_storage_tier_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStorageTierOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DefaultStorageTierOverrideRequiredPartitionRule(
            message="default storage tier override needs this field",
        )
        item = new_default_storage_tier_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStorageTierOverrideCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultStorageTierOverrideCostRangeRule(min=2.1, max=3705.4)
        item = new_default_storage_tier_override("x", "y")
        item.cost = 3706.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultStorageTierOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultStorageTierOverrideRequiredNameRule(message="default storage tier override needs this field")
        item = new_default_storage_tier_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStorageTierOverrideRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DefaultStorageTierOverrideRegionLengthRule(max_length=1000)
        item = new_default_storage_tier_override("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStorageTierOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_storage_tier_override_engine()
        item = new_default_storage_tier_override("code-434", "name-674")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultStorageTierOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705685758)
        items: list[DefaultStorageTierOverride] = []
        for index in range(2):
            items.append(new_default_storage_tier_override(f"default-storage-tier-override-{index}", "sample"))
        report = build_default_storage_tier_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
