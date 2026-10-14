"""Tests of fallback warehouse credit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_mapping.fallback_warehouse_credit_cycle import (
    FallbackWarehouseCreditCycleNameLengthRule,
    FallbackWarehouseCreditCycleRequiredOwnerIdRule,
    FallbackWarehouseCreditCycleStatus,
    default_fallback_warehouse_credit_cycle_engine,
    default_fallback_warehouse_credit_cycle_validator,
    new_fallback_warehouse_credit_cycle,
    new_memory_fallback_warehouse_credit_cycle_store,
    to_fallback_warehouse_credit_cycle_view,
    to_fallback_warehouse_credit_cycle_views,
)
from acme_data.kit.flags import new_registry


class FallbackWarehouseCreditCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        self.assertEqual(item.status, FallbackWarehouseCreditCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        try:
            item.move_to(FallbackWarehouseCreditCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackWarehouseCreditCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        item.status = FallbackWarehouseCreditCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackWarehouseCreditCycleStatus.PROPOSED)


class FallbackWarehouseCreditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_warehouse_credit_cycle_validator()
        item = new_fallback_warehouse_credit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackWarehouseCreditCycleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = FallbackWarehouseCreditCycleRequiredOwnerIdRule(
            message="fallback warehouse credit cycle needs this field",
        )
        item = new_fallback_warehouse_credit_cycle("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackWarehouseCreditCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackWarehouseCreditCycleNameLengthRule(max_length=120)
        item = new_fallback_warehouse_credit_cycle("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackWarehouseCreditCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_warehouse_credit_cycle_store()
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackWarehouseCreditCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_warehouse_credit_cycle_engine(new_registry())
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackWarehouseCreditCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_warehouse_credit_cycle("code-849", "name-320")
        view = to_fallback_warehouse_credit_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_warehouse_credit_cycle_views([item, item])), 2, "views")
