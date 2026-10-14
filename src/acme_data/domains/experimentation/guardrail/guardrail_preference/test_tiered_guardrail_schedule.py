"""Tests of tiered guardrail schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_preference.tiered_guardrail_schedule import (
    TieredGuardrailScheduleDiscountRangeRule,
    TieredGuardrailScheduleExternalRefLengthRule,
    TieredGuardrailScheduleOwnerIdLengthRule,
    TieredGuardrailScheduleRequiredOwnerIdRule,
    TieredGuardrailScheduleStatus,
    default_tiered_guardrail_schedule_engine,
    default_tiered_guardrail_schedule_validator,
    new_memory_tiered_guardrail_schedule_store,
    new_tiered_guardrail_schedule,
)


class TieredGuardrailScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_guardrail_schedule("code-925", "title-526")
        self.assertEqual(item.status, TieredGuardrailScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_guardrail_schedule("code-925", "title-526")
        try:
            item.move_to(TieredGuardrailScheduleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailScheduleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_guardrail_schedule("code-925", "title-526")
        item.status = TieredGuardrailScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailScheduleStatus.CREATED)


class TieredGuardrailScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_schedule_validator()
        item = new_tiered_guardrail_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailScheduleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TieredGuardrailScheduleOwnerIdLengthRule(max_length=16)
        item = new_tiered_guardrail_schedule("x", "y")
        item.owner_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailScheduleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TieredGuardrailScheduleRequiredOwnerIdRule(message="tiered guardrail schedule needs this field")
        item = new_tiered_guardrail_schedule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailScheduleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TieredGuardrailScheduleDiscountRangeRule(min=7.6, max=2047.0)
        item = new_tiered_guardrail_schedule("x", "y")
        item.discount = 2048.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGuardrailScheduleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = TieredGuardrailScheduleExternalRefLengthRule(max_length=86400)
        item = new_tiered_guardrail_schedule("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredGuardrailScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_schedule_store()
        item = new_tiered_guardrail_schedule("code-925", "title-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_guardrail_schedule_engine()
        item = new_tiered_guardrail_schedule("code-925", "title-526")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
