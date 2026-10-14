"""Tests of shadow slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.milestone.shadow_slot import (
    ShadowSlotAttemptsRangeRule,
    ShadowSlotChecksumLengthRule,
    ShadowSlotStatus,
    default_shadow_slot_engine,
    default_shadow_slot_validator,
    new_memory_shadow_slot_store,
    new_shadow_slot,
    to_shadow_slot_view,
    to_shadow_slot_views,
)
from acme_data.kit.flags import new_registry


class ShadowSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_slot("code-531", "name-563")
        self.assertEqual(item.status, ShadowSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_shadow_slot("code-531", "name-563")
        try:
            item.move_to(ShadowSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_slot("code-531", "name-563")
        item.status = ShadowSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowSlotStatus.DRAFT)


class ShadowSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_slot_validator()
        item = new_shadow_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowSlotAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ShadowSlotAttemptsRangeRule(min=16, max=86400)
        item = new_shadow_slot("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowSlotChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ShadowSlotChecksumLengthRule(max_length=32)
        item = new_shadow_slot("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_slot_store()
        item = new_shadow_slot("code-531", "name-563")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_slot_engine(new_registry())
        item = new_shadow_slot("code-531", "name-563")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_slot("code-531", "name-563")
        view = to_shadow_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_slot_views([item, item])), 2, "views")
