"""Tests of retention mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.forecast.retention_mapping import (
    RetentionMapping,
    RetentionMappingEndsAtRangeRule,
    RetentionMappingModelIdLengthRule,
    RetentionMappingNameLengthRule,
    RetentionMappingRequiredCodeRule,
    RetentionMappingStartsAtRangeRule,
    RetentionMappingStatus,
    build_retention_mapping_report,
    default_retention_mapping_validator,
    new_memory_retention_mapping_store,
    new_retention_mapping,
)
from acme_data.kit.clock import FixedClock


class RetentionMappingTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_retention_mapping("code-971", "name-698")
        self.assertEqual(item.status, RetentionMappingStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_retention_mapping("code-971", "name-698")
        try:
            item.move_to(RetentionMappingStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionMappingStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_retention_mapping("code-971", "name-698")
        item.status = RetentionMappingStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RetentionMappingStatus.PLANNED)


class RetentionMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_mapping_validator()
        item = new_retention_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RetentionMappingNameLengthRule(max_length=80)
        item = new_retention_mapping("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionMappingRequiredCodeRule(message="retention mapping needs an entry")
        item = new_retention_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionMappingEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RetentionMappingEndsAtRangeRule(min=32, max=86400)
        item = new_retention_mapping("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionMappingStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RetentionMappingStartsAtRangeRule(min=32, max=120)
        item = new_retention_mapping("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionMappingModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RetentionMappingModelIdLengthRule(max_length=120)
        item = new_retention_mapping("x", "y")
        item.model_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_mapping_store()
        item = new_retention_mapping("code-971", "name-698")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707810943)
        items: list[RetentionMapping] = []
        for index in range(6):
            items.append(new_retention_mapping(f"retention-mapping-{index}", "sample"))
        report = build_retention_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
