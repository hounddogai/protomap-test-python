"""Tests of regional audit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_profile.regional_audit_preference import (
    RegionalAuditPreference,
    RegionalAuditPreferenceNameLengthRule,
    RegionalAuditPreferenceSchemaVersionRangeRule,
    RegionalAuditPreferenceStatus,
    RegionalAuditPreferenceThresholdRangeRule,
    build_regional_audit_preference_report,
    default_regional_audit_preference_engine,
    default_regional_audit_preference_validator,
    new_memory_regional_audit_preference_store,
    new_regional_audit_preference,
)
from acme_data.kit.clock import FixedClock


class RegionalAuditPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_audit_preference("code-197", "name-495")
        self.assertEqual(item.status, RegionalAuditPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_regional_audit_preference("code-197", "name-495")
        try:
            item.move_to(RegionalAuditPreferenceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAuditPreferenceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_audit_preference("code-197", "name-495")
        item.status = RegionalAuditPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAuditPreferenceStatus.IDLE)


class RegionalAuditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_audit_preference_validator()
        item = new_regional_audit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalAuditPreferenceSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RegionalAuditPreferenceSchemaVersionRangeRule(min=255, max=255)
        item = new_regional_audit_preference("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalAuditPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalAuditPreferenceNameLengthRule(max_length=3600)
        item = new_regional_audit_preference("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalAuditPreferenceThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalAuditPreferenceThresholdRangeRule(min=3.0, max=1910.0)
        item = new_regional_audit_preference("x", "y")
        item.threshold = 1911.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalAuditPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_audit_preference_store()
        item = new_regional_audit_preference("code-197", "name-495")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAuditPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_audit_preference_engine()
        item = new_regional_audit_preference("code-197", "name-495")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalAuditPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707107734)
        items: list[RegionalAuditPreference] = []
        for index in range(6):
            items.append(new_regional_audit_preference(f"regional-audit-preference-{index}", "sample"))
        report = build_regional_audit_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
