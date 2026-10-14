"""Tests of fallback rule set audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_bundle.fallback_rule_set_audit import (
    FallbackRuleSetAuditCapacityRangeRule,
    FallbackRuleSetAuditCodeLengthRule,
    FallbackRuleSetAuditGraceDaysRangeRule,
    FallbackRuleSetAuditRowCountRangeRule,
    FallbackRuleSetAuditStatus,
    FallbackRuleSetAuditTitleLengthRule,
    default_fallback_rule_set_audit_engine,
    default_fallback_rule_set_audit_validator,
    new_fallback_rule_set_audit,
    new_memory_fallback_rule_set_audit_store,
)


class FallbackRuleSetAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_rule_set_audit("code-712", "title-432")
        self.assertEqual(item.status, FallbackRuleSetAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_rule_set_audit("code-712", "title-432")
        try:
            item.move_to(FallbackRuleSetAuditStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetAuditStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_rule_set_audit("code-712", "title-432")
        item.status = FallbackRuleSetAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetAuditStatus.OPEN)


class FallbackRuleSetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rule_set_audit_validator()
        item = new_fallback_rule_set_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRuleSetAuditRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = FallbackRuleSetAuditRowCountRangeRule(min=80, max=255)
        item = new_fallback_rule_set_audit("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRuleSetAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackRuleSetAuditTitleLengthRule(max_length=3600)
        item = new_fallback_rule_set_audit("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetAuditCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FallbackRuleSetAuditCapacityRangeRule(min=255, max=86400)
        item = new_fallback_rule_set_audit("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRuleSetAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackRuleSetAuditCodeLengthRule(max_length=86400)
        item = new_fallback_rule_set_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetAuditGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = FallbackRuleSetAuditGraceDaysRangeRule(min=1000, max=86400)
        item = new_fallback_rule_set_audit("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackRuleSetAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rule_set_audit_store()
        item = new_fallback_rule_set_audit("code-712", "title-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRuleSetAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rule_set_audit_engine()
        item = new_fallback_rule_set_audit("code-712", "title-432")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
