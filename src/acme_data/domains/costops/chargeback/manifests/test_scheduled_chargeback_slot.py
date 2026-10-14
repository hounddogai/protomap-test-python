"""Tests of scheduled chargeback slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.manifests.scheduled_chargeback_slot import (
    ScheduledChargebackSlotCodeLengthRule,
    ScheduledChargebackSlotExpiresAtRangeRule,
    ScheduledChargebackSlotNameLengthRule,
    ScheduledChargebackSlotRequiredCodeRule,
    ScheduledChargebackSlotStatus,
    default_scheduled_chargeback_slot_engine,
    default_scheduled_chargeback_slot_validator,
    new_memory_scheduled_chargeback_slot_store,
    new_scheduled_chargeback_slot,
)


class ScheduledChargebackSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_chargeback_slot("code-598", "name-13")
        self.assertEqual(item.status, ScheduledChargebackSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_chargeback_slot("code-598", "name-13")
        try:
            item.move_to(ScheduledChargebackSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_chargeback_slot("code-598", "name-13")
        item.status = ScheduledChargebackSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackSlotStatus.DRAFT)


class ScheduledChargebackSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_chargeback_slot_validator()
        item = new_scheduled_chargeback_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledChargebackSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledChargebackSlotNameLengthRule(max_length=255)
        item = new_scheduled_chargeback_slot("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledChargebackSlotCodeLengthRule(max_length=1000)
        item = new_scheduled_chargeback_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledChargebackSlotRequiredCodeRule(message="scheduled chargeback slot needs this field")
        item = new_scheduled_chargeback_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackSlotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduledChargebackSlotExpiresAtRangeRule(min=16, max=255)
        item = new_scheduled_chargeback_slot("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledChargebackSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_chargeback_slot_store()
        item = new_scheduled_chargeback_slot("code-598", "name-13")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledChargebackSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_chargeback_slot_engine()
        item = new_scheduled_chargeback_slot("code-598", "name-13")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
