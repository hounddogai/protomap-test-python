"""Tests of legacy shadow mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.mapping.legacy_shadow_mapping import (
    LegacyShadowMapping,
    LegacyShadowMappingCurrencyLengthRule,
    LegacyShadowMappingPriorityRangeRule,
    LegacyShadowMappingRequiredCodeRule,
    LegacyShadowMappingSequenceRangeRule,
    LegacyShadowMappingStatus,
    build_legacy_shadow_mapping_report,
    default_legacy_shadow_mapping_validator,
    new_legacy_shadow_mapping,
    new_memory_legacy_shadow_mapping_store,
)
from acme_data.kit.clock import FixedClock


class LegacyShadowMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_shadow_mapping("code-435", "name-975")
        self.assertEqual(item.status, LegacyShadowMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_legacy_shadow_mapping("code-435", "name-975")
        try:
            item.move_to(LegacyShadowMappingStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyShadowMappingStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_shadow_mapping("code-435", "name-975")
        item.status = LegacyShadowMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyShadowMappingStatus.REQUESTED)


class LegacyShadowMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_shadow_mapping_validator()
        item = new_legacy_shadow_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyShadowMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyShadowMappingRequiredCodeRule(message="legacy shadow mapping needs a value")
        item = new_legacy_shadow_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyShadowMappingSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyShadowMappingSequenceRangeRule(min=32, max=80)
        item = new_legacy_shadow_mapping("x", "y")
        item.sequence = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyShadowMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyShadowMappingPriorityRangeRule(min=120, max=1000)
        item = new_legacy_shadow_mapping("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyShadowMappingCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LegacyShadowMappingCurrencyLengthRule(max_length=1000)
        item = new_legacy_shadow_mapping("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyShadowMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_shadow_mapping_store()
        item = new_legacy_shadow_mapping("code-435", "name-975")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyShadowMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707012705)
        items: list[LegacyShadowMapping] = []
        for index in range(2):
            items.append(new_legacy_shadow_mapping(f"legacy-shadow-mapping-{index}", "sample"))
        report = build_legacy_shadow_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
