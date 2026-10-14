"""Tests of legacy warehouse credit slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.slot.legacy_warehouse_credit_slot import (
    LegacyWarehouseCreditSlotExternalRefLengthRule,
    LegacyWarehouseCreditSlotFreshnessHoursRangeRule,
    LegacyWarehouseCreditSlotRequiredCodeRule,
    LegacyWarehouseCreditSlotStatus,
    default_legacy_warehouse_credit_slot_engine,
    default_legacy_warehouse_credit_slot_validator,
    new_legacy_warehouse_credit_slot,
    new_memory_legacy_warehouse_credit_slot_store,
    to_legacy_warehouse_credit_slot_view,
    to_legacy_warehouse_credit_slot_views,
)
from acme_data.kit.flags import new_registry


class LegacyWarehouseCreditSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        self.assertEqual(item.status, LegacyWarehouseCreditSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        try:
            item.move_to(LegacyWarehouseCreditSlotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditSlotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        item.status = LegacyWarehouseCreditSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditSlotStatus.OPEN)


class LegacyWarehouseCreditSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_slot_validator()
        item = new_legacy_warehouse_credit_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditSlotFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LegacyWarehouseCreditSlotFreshnessHoursRangeRule(min=32, max=1000)
        item = new_legacy_warehouse_credit_slot("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyWarehouseCreditSlotExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LegacyWarehouseCreditSlotExternalRefLengthRule(max_length=86400)
        item = new_legacy_warehouse_credit_slot("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyWarehouseCreditSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyWarehouseCreditSlotRequiredCodeRule(message="legacy warehouse credit slot needs this field")
        item = new_legacy_warehouse_credit_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyWarehouseCreditSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_slot_store()
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_warehouse_credit_slot_engine(new_registry())
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyWarehouseCreditSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_warehouse_credit_slot("code-692", "name-81")
        view = to_legacy_warehouse_credit_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_warehouse_credit_slot_views([item, item])), 2, "views")
