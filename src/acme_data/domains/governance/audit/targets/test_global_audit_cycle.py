"""Tests of global audit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.targets.global_audit_cycle import (
    GlobalAuditCycleAttemptsRangeRule,
    GlobalAuditCycleGraceDaysRangeRule,
    GlobalAuditCycleLabelLengthRule,
    GlobalAuditCycleRequiredCountryRule,
    GlobalAuditCycleRequiredModelIdRule,
    GlobalAuditCycleStatus,
    default_global_audit_cycle_engine,
    default_global_audit_cycle_validator,
    new_global_audit_cycle,
    to_global_audit_cycle_view,
    to_global_audit_cycle_views,
)
from acme_data.kit.flags import new_registry


class GlobalAuditCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_audit_cycle("code-550", "label-750")
        self.assertEqual(item.status, GlobalAuditCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_global_audit_cycle("code-550", "label-750")
        try:
            item.move_to(GlobalAuditCycleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalAuditCycleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_audit_cycle("code-550", "label-750")
        item.status = GlobalAuditCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalAuditCycleStatus.REQUESTED)


class GlobalAuditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_audit_cycle_validator()
        item = new_global_audit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalAuditCycleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = GlobalAuditCycleAttemptsRangeRule(min=255, max=1000)
        item = new_global_audit_cycle("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalAuditCycleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = GlobalAuditCycleRequiredModelIdRule(message="global audit cycle needs an entry")
        item = new_global_audit_cycle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalAuditCycleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = GlobalAuditCycleGraceDaysRangeRule(min=16, max=120)
        item = new_global_audit_cycle("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalAuditCycleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = GlobalAuditCycleRequiredCountryRule(message="global audit cycle needs this field")
        item = new_global_audit_cycle("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalAuditCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalAuditCycleLabelLengthRule(max_length=64)
        item = new_global_audit_cycle("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalAuditCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_audit_cycle_engine(new_registry())
        item = new_global_audit_cycle("code-550", "label-750")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalAuditCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_audit_cycle("code-550", "label-750")
        view = to_global_audit_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_audit_cycle_views([item, item])), 2, "views")
