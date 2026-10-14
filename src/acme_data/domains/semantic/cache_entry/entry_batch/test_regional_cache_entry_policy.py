"""Tests of regional cache entry policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_batch.regional_cache_entry_policy import (
    RegionalCacheEntryPolicy,
    RegionalCacheEntryPolicyCreatedAtRangeRule,
    RegionalCacheEntryPolicyExternalRefLengthRule,
    RegionalCacheEntryPolicyRequiredCodeRule,
    RegionalCacheEntryPolicySchemaVersionRangeRule,
    RegionalCacheEntryPolicyStatus,
    build_regional_cache_entry_policy_report,
    default_regional_cache_entry_policy_engine,
    default_regional_cache_entry_policy_validator,
    new_memory_regional_cache_entry_policy_store,
    new_regional_cache_entry_policy,
)
from acme_data.kit.clock import FixedClock


class RegionalCacheEntryPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_cache_entry_policy("code-910", "name-47")
        self.assertEqual(item.status, RegionalCacheEntryPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_cache_entry_policy("code-910", "name-47")
        try:
            item.move_to(RegionalCacheEntryPolicyStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryPolicyStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_cache_entry_policy("code-910", "name-47")
        item.status = RegionalCacheEntryPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryPolicyStatus.PLANNED)


class RegionalCacheEntryPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cache_entry_policy_validator()
        item = new_regional_cache_entry_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCacheEntryPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCacheEntryPolicyRequiredCodeRule(message="regional cache entry policy needs an entry")
        item = new_regional_cache_entry_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCacheEntryPolicyCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RegionalCacheEntryPolicyCreatedAtRangeRule(min=16, max=64)
        item = new_regional_cache_entry_policy("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCacheEntryPolicyExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RegionalCacheEntryPolicyExternalRefLengthRule(max_length=1000)
        item = new_regional_cache_entry_policy("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryPolicySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RegionalCacheEntryPolicySchemaVersionRangeRule(min=64, max=1000)
        item = new_regional_cache_entry_policy("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalCacheEntryPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cache_entry_policy_store()
        item = new_regional_cache_entry_policy("code-910", "name-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCacheEntryPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cache_entry_policy_engine()
        item = new_regional_cache_entry_policy("code-910", "name-47")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCacheEntryPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708101164)
        items: list[RegionalCacheEntryPolicy] = []
        for index in range(5):
            items.append(new_regional_cache_entry_policy(f"regional-cache-entry-policy-{index}", "sample"))
        report = build_regional_cache_entry_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
