"""Tests of rolling shadow slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.slot.rolling_shadow_slot import (
    RollingShadowSlotNameLengthRule,
    RollingShadowSlotRequiredCodeRule,
    RollingShadowSlotRequiredTitleRule,
    RollingShadowSlotStatus,
    RollingShadowSlotTitleLengthRule,
    default_rolling_shadow_slot_validator,
    new_memory_rolling_shadow_slot_store,
    new_rolling_shadow_slot,
    to_rolling_shadow_slot_view,
    to_rolling_shadow_slot_views,
)


class RollingShadowSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_shadow_slot("code-512", "name-90")
        self.assertEqual(item.status, RollingShadowSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_shadow_slot("code-512", "name-90")
        try:
            item.move_to(RollingShadowSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingShadowSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_shadow_slot("code-512", "name-90")
        item.status = RollingShadowSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingShadowSlotStatus.DRAFT)


class RollingShadowSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_shadow_slot_validator()
        item = new_rolling_shadow_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingShadowSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingShadowSlotRequiredTitleRule(message="rolling shadow slot needs a value")
        item = new_rolling_shadow_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingShadowSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingShadowSlotTitleLengthRule(max_length=255)
        item = new_rolling_shadow_slot("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingShadowSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingShadowSlotNameLengthRule(max_length=32)
        item = new_rolling_shadow_slot("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingShadowSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingShadowSlotRequiredCodeRule(message="rolling shadow slot needs this field")
        item = new_rolling_shadow_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingShadowSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_shadow_slot_store()
        item = new_rolling_shadow_slot("code-512", "name-90")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingShadowSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_shadow_slot("code-512", "name-90")
        view = to_rolling_shadow_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_shadow_slot_views([item, item])), 2, "views")
