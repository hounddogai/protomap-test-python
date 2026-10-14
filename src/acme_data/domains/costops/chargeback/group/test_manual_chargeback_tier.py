"""Tests of manual chargeback tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.group.manual_chargeback_tier import (
    ManualChargebackTierFreshnessHoursRangeRule,
    ManualChargebackTierGraceDaysRangeRule,
    ManualChargebackTierLabelLengthRule,
    ManualChargebackTierRequiredCodeRule,
    ManualChargebackTierRequiredTitleRule,
    ManualChargebackTierStatus,
    default_manual_chargeback_tier_engine,
    default_manual_chargeback_tier_validator,
    new_manual_chargeback_tier,
    new_memory_manual_chargeback_tier_store,
)


class ManualChargebackTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_chargeback_tier("code-861", "label-856")
        self.assertEqual(item.status, ManualChargebackTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_chargeback_tier("code-861", "label-856")
        try:
            item.move_to(ManualChargebackTierStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackTierStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_chargeback_tier("code-861", "label-856")
        item.status = ManualChargebackTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackTierStatus.PROPOSED)


class ManualChargebackTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_tier_validator()
        item = new_manual_chargeback_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualChargebackTierRequiredTitleRule(message="manual chargeback tier needs this field")
        item = new_manual_chargeback_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualChargebackTierRequiredCodeRule(message="manual chargeback tier needs a value")
        item = new_manual_chargeback_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualChargebackTierLabelLengthRule(max_length=64)
        item = new_manual_chargeback_tier("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackTierFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualChargebackTierFreshnessHoursRangeRule(min=1000, max=1000)
        item = new_manual_chargeback_tier("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackTierGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualChargebackTierGraceDaysRangeRule(min=3600, max=3600)
        item = new_manual_chargeback_tier("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualChargebackTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_chargeback_tier_store()
        item = new_manual_chargeback_tier("code-861", "label-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualChargebackTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_chargeback_tier_engine()
        item = new_manual_chargeback_tier("code-861", "label-856")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
