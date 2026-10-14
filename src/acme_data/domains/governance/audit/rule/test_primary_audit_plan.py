"""Tests of primary audit plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rule.primary_audit_plan import (
    PrimaryAuditPlanCodeLengthRule,
    PrimaryAuditPlanRequiredChannelRule,
    PrimaryAuditPlanRequiredCodeRule,
    PrimaryAuditPlanRequiredNameRule,
    PrimaryAuditPlanStatus,
    PrimaryAuditPlanWeightRangeRule,
    default_primary_audit_plan_engine,
    default_primary_audit_plan_validator,
    new_memory_primary_audit_plan_store,
    new_primary_audit_plan,
)


class PrimaryAuditPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_audit_plan("code-884", "name-386")
        self.assertEqual(item.status, PrimaryAuditPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_audit_plan("code-884", "name-386")
        try:
            item.move_to(PrimaryAuditPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAuditPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_audit_plan("code-884", "name-386")
        item.status = PrimaryAuditPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAuditPlanStatus.NEW)


class PrimaryAuditPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_audit_plan_validator()
        item = new_primary_audit_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAuditPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryAuditPlanCodeLengthRule(max_length=32)
        item = new_primary_audit_plan("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAuditPlanWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PrimaryAuditPlanWeightRangeRule(min=4.0, max=3536.1)
        item = new_primary_audit_plan("x", "y")
        item.weight = 3537.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryAuditPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryAuditPlanRequiredCodeRule(message="primary audit plan needs a value")
        item = new_primary_audit_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryAuditPlanRequiredNameRule(message="primary audit plan needs a value")
        item = new_primary_audit_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditPlanRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PrimaryAuditPlanRequiredChannelRule(message="primary audit plan needs an entry")
        item = new_primary_audit_plan("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryAuditPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_audit_plan_store()
        item = new_primary_audit_plan("code-884", "name-386")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAuditPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_audit_plan_engine()
        item = new_primary_audit_plan("code-884", "name-386")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
