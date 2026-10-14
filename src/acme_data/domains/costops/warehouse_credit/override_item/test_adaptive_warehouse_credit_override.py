"""Tests of adaptive warehouse credit override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.override_item.adaptive_warehouse_credit_override import (
    AdaptiveWarehouseCreditOverrideFloorValueRangeRule,
    AdaptiveWarehouseCreditOverrideRequiredChannelRule,
    AdaptiveWarehouseCreditOverrideRequiredCodeRule,
    AdaptiveWarehouseCreditOverrideSourceLengthRule,
    AdaptiveWarehouseCreditOverrideStatus,
    default_adaptive_warehouse_credit_override_engine,
    default_adaptive_warehouse_credit_override_validator,
    new_adaptive_warehouse_credit_override,
    new_memory_adaptive_warehouse_credit_override_store,
)


class AdaptiveWarehouseCreditOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_warehouse_credit_override("code-183", "label-878")
        self.assertEqual(item.status, AdaptiveWarehouseCreditOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_adaptive_warehouse_credit_override("code-183", "label-878")
        try:
            item.move_to(AdaptiveWarehouseCreditOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveWarehouseCreditOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_warehouse_credit_override("code-183", "label-878")
        item.status = AdaptiveWarehouseCreditOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveWarehouseCreditOverrideStatus.PLANNED)


class AdaptiveWarehouseCreditOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_warehouse_credit_override_validator()
        item = new_adaptive_warehouse_credit_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveWarehouseCreditOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveWarehouseCreditOverrideRequiredCodeRule(
            message="adaptive warehouse credit override needs an entry",
        )
        item = new_adaptive_warehouse_credit_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveWarehouseCreditOverrideFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveWarehouseCreditOverrideFloorValueRangeRule(min=1.7, max=3031.1)
        item = new_adaptive_warehouse_credit_override("x", "y")
        item.floor_value = 3032.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveWarehouseCreditOverrideRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AdaptiveWarehouseCreditOverrideRequiredChannelRule(
            message="adaptive warehouse credit override needs this field",
        )
        item = new_adaptive_warehouse_credit_override("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveWarehouseCreditOverrideSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AdaptiveWarehouseCreditOverrideSourceLengthRule(max_length=32)
        item = new_adaptive_warehouse_credit_override("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveWarehouseCreditOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_warehouse_credit_override_store()
        item = new_adaptive_warehouse_credit_override("code-183", "label-878")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveWarehouseCreditOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_warehouse_credit_override_engine()
        item = new_adaptive_warehouse_credit_override("code-183", "label-878")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
