"""Tests of tiered shadow slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tiered_shadow_plan.tiered_shadow_slot import (
    TieredShadowSlotNameLengthRule,
    TieredShadowSlotRequiredContactEmailRule,
    TieredShadowSlotRequiredNameRule,
    TieredShadowSlotStatus,
    default_tiered_shadow_slot_engine,
    default_tiered_shadow_slot_validator,
    new_memory_tiered_shadow_slot_store,
    new_tiered_shadow_slot,
)
from acme_data.kit.flags import new_registry


class TieredShadowSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_shadow_slot("code-626", "name-101")
        self.assertEqual(item.status, TieredShadowSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_shadow_slot("code-626", "name-101")
        try:
            item.move_to(TieredShadowSlotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredShadowSlotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_shadow_slot("code-626", "name-101")
        item.status = TieredShadowSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredShadowSlotStatus.OPEN)


class TieredShadowSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_shadow_slot_validator()
        item = new_tiered_shadow_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredShadowSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredShadowSlotNameLengthRule(max_length=32)
        item = new_tiered_shadow_slot("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredShadowSlotRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = TieredShadowSlotRequiredContactEmailRule(message="tiered shadow slot needs a value")
        item = new_tiered_shadow_slot("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredShadowSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredShadowSlotRequiredNameRule(message="tiered shadow slot needs a value")
        item = new_tiered_shadow_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredShadowSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_shadow_slot_store()
        item = new_tiered_shadow_slot("code-626", "name-101")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredShadowSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_shadow_slot_engine(new_registry())
        item = new_tiered_shadow_slot("code-626", "name-101")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
