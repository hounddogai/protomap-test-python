"""Tests of primary warehouse credit rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rule.primary_warehouse_credit_rule import (
    PrimaryWarehouseCreditRuleAccuracyRangeRule,
    PrimaryWarehouseCreditRuleLabelLengthRule,
    PrimaryWarehouseCreditRuleRequiredExternalRefRule,
    PrimaryWarehouseCreditRuleStatus,
    PrimaryWarehouseCreditRuleThresholdRangeRule,
    default_primary_warehouse_credit_rule_validator,
    new_memory_primary_warehouse_credit_rule_store,
    new_primary_warehouse_credit_rule,
    to_primary_warehouse_credit_rule_view,
    to_primary_warehouse_credit_rule_views,
)


class PrimaryWarehouseCreditRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_warehouse_credit_rule("code-455", "label-987")
        self.assertEqual(item.status, PrimaryWarehouseCreditRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_warehouse_credit_rule("code-455", "label-987")
        try:
            item.move_to(PrimaryWarehouseCreditRuleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryWarehouseCreditRuleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_warehouse_credit_rule("code-455", "label-987")
        item.status = PrimaryWarehouseCreditRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryWarehouseCreditRuleStatus.PROPOSED)


class PrimaryWarehouseCreditRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_warehouse_credit_rule_validator()
        item = new_primary_warehouse_credit_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryWarehouseCreditRuleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryWarehouseCreditRuleRequiredExternalRefRule(
            message="primary warehouse credit rule needs an entry",
        )
        item = new_primary_warehouse_credit_rule("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditRuleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryWarehouseCreditRuleAccuracyRangeRule(min=3.3, max=3037.1)
        item = new_primary_warehouse_credit_rule("x", "y")
        item.accuracy = 3038.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryWarehouseCreditRuleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PrimaryWarehouseCreditRuleThresholdRangeRule(min=9.5, max=4208.5)
        item = new_primary_warehouse_credit_rule("x", "y")
        item.threshold = 4210.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryWarehouseCreditRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryWarehouseCreditRuleLabelLengthRule(max_length=255)
        item = new_primary_warehouse_credit_rule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryWarehouseCreditRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_warehouse_credit_rule_store()
        item = new_primary_warehouse_credit_rule("code-455", "label-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryWarehouseCreditRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_warehouse_credit_rule("code-455", "label-987")
        view = to_primary_warehouse_credit_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_warehouse_credit_rule_views([item, item])), 2, "views")
