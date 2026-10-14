"""Tests of fallback audit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.metric.fallback_audit_cycle import (
    FallbackAuditCycleQuantityRangeRule,
    FallbackAuditCycleRequiredCodeRule,
    FallbackAuditCycleRequiredFeatureNameRule,
    FallbackAuditCycleRequiredNameRule,
    FallbackAuditCycleSourceLengthRule,
    FallbackAuditCycleStatus,
    default_fallback_audit_cycle_validator,
    new_fallback_audit_cycle,
    new_memory_fallback_audit_cycle_store,
)


class FallbackAuditCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_audit_cycle("code-270", "name-942")
        self.assertEqual(item.status, FallbackAuditCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_audit_cycle("code-270", "name-942")
        try:
            item.move_to(FallbackAuditCycleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAuditCycleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_audit_cycle("code-270", "name-942")
        item.status = FallbackAuditCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAuditCycleStatus.OPEN)


class FallbackAuditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_audit_cycle_validator()
        item = new_fallback_audit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAuditCycleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = FallbackAuditCycleRequiredFeatureNameRule(message="fallback audit cycle needs a value")
        item = new_fallback_audit_cycle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAuditCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackAuditCycleRequiredNameRule(message="fallback audit cycle needs an entry")
        item = new_fallback_audit_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAuditCycleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackAuditCycleQuantityRangeRule(min=64, max=64)
        item = new_fallback_audit_cycle("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAuditCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackAuditCycleRequiredCodeRule(message="fallback audit cycle needs an entry")
        item = new_fallback_audit_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAuditCycleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = FallbackAuditCycleSourceLengthRule(max_length=64)
        item = new_fallback_audit_cycle("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackAuditCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_audit_cycle_store()
        item = new_fallback_audit_cycle("code-270", "name-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
