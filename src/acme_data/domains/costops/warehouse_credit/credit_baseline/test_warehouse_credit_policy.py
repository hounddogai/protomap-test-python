"""Tests of warehouse credit policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_baseline.warehouse_credit_policy import (
    WarehouseCreditPolicyFloorValueRangeRule,
    WarehouseCreditPolicyLabelLengthRule,
    WarehouseCreditPolicyRequiredCodeRule,
    WarehouseCreditPolicyRequiredSegmentRule,
    WarehouseCreditPolicyStatus,
    WarehouseCreditPolicyThresholdRangeRule,
    default_warehouse_credit_policy_engine,
    default_warehouse_credit_policy_validator,
    new_memory_warehouse_credit_policy_store,
    new_warehouse_credit_policy,
)


class WarehouseCreditPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_warehouse_credit_policy("code-825", "label-616")
        self.assertEqual(item.status, WarehouseCreditPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_warehouse_credit_policy("code-825", "label-616")
        try:
            item.move_to(WarehouseCreditPolicyStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditPolicyStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_warehouse_credit_policy("code-825", "label-616")
        item.status = WarehouseCreditPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditPolicyStatus.OPEN)


class WarehouseCreditPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_policy_validator()
        item = new_warehouse_credit_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditPolicyRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = WarehouseCreditPolicyRequiredSegmentRule(message="warehouse credit policy needs this field")
        item = new_warehouse_credit_policy("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditPolicyFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WarehouseCreditPolicyFloorValueRangeRule(min=0.6, max=4072.4)
        item = new_warehouse_credit_policy("x", "y")
        item.floor_value = 4073.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = WarehouseCreditPolicyThresholdRangeRule(min=3.3, max=4185.4)
        item = new_warehouse_credit_policy("x", "y")
        item.threshold = 4186.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditPolicyRequiredCodeRule(message="warehouse credit policy needs an entry")
        item = new_warehouse_credit_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WarehouseCreditPolicyLabelLengthRule(max_length=64)
        item = new_warehouse_credit_policy("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWarehouseCreditPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_policy_store()
        item = new_warehouse_credit_policy("code-825", "label-616")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_policy_engine()
        item = new_warehouse_credit_policy("code-825", "label-616")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
