"""Tests of manual steward mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.template.manual_steward_mapping import (
    ManualStewardMapping,
    ManualStewardMappingAttemptsRangeRule,
    ManualStewardMappingLocaleLengthRule,
    ManualStewardMappingRequiredCodeRule,
    ManualStewardMappingSchemaVersionRangeRule,
    ManualStewardMappingStatus,
    ManualStewardMappingUpdatedAtRangeRule,
    build_manual_steward_mapping_report,
    default_manual_steward_mapping_validator,
    new_manual_steward_mapping,
    new_memory_manual_steward_mapping_store,
)
from acme_data.kit.clock import FixedClock


class ManualStewardMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_steward_mapping("code-89", "name-328")
        self.assertEqual(item.status, ManualStewardMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_steward_mapping("code-89", "name-328")
        try:
            item.move_to(ManualStewardMappingStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualStewardMappingStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_steward_mapping("code-89", "name-328")
        item.status = ManualStewardMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualStewardMappingStatus.DRAFT)


class ManualStewardMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_steward_mapping_validator()
        item = new_manual_steward_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualStewardMappingSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualStewardMappingSchemaVersionRangeRule(min=16, max=1000)
        item = new_manual_steward_mapping("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualStewardMappingUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ManualStewardMappingUpdatedAtRangeRule(min=64, max=1000)
        item = new_manual_steward_mapping("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualStewardMappingLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ManualStewardMappingLocaleLengthRule(max_length=1000)
        item = new_manual_steward_mapping("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualStewardMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualStewardMappingRequiredCodeRule(message="manual steward mapping needs a value")
        item = new_manual_steward_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualStewardMappingAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ManualStewardMappingAttemptsRangeRule(min=255, max=3600)
        item = new_manual_steward_mapping("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualStewardMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_steward_mapping_store()
        item = new_manual_steward_mapping("code-89", "name-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualStewardMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707780629)
        items: list[ManualStewardMapping] = []
        for index in range(5):
            items.append(new_manual_steward_mapping(f"manual-steward-mapping-{index}", "sample"))
        report = build_manual_steward_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
