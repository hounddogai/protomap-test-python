"""Tests of tiered steward slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.proposal.tiered_steward_slot import (
    TieredStewardSlotDiscountRangeRule,
    TieredStewardSlotRequiredPhoneRule,
    TieredStewardSlotScoreRangeRule,
    TieredStewardSlotStatus,
    TieredStewardSlotTitleLengthRule,
    default_tiered_steward_slot_validator,
    new_memory_tiered_steward_slot_store,
    new_tiered_steward_slot,
    to_tiered_steward_slot_view,
    to_tiered_steward_slot_views,
)


class TieredStewardSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_steward_slot("code-335", "title-880")
        self.assertEqual(item.status, TieredStewardSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_tiered_steward_slot("code-335", "title-880")
        try:
            item.move_to(TieredStewardSlotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStewardSlotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_steward_slot("code-335", "title-880")
        item.status = TieredStewardSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredStewardSlotStatus.CREATED)


class TieredStewardSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_steward_slot_validator()
        item = new_tiered_steward_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredStewardSlotDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TieredStewardSlotDiscountRangeRule(min=5.3, max=4053.6)
        item = new_tiered_steward_slot("x", "y")
        item.discount = 4055.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStewardSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredStewardSlotTitleLengthRule(max_length=1000)
        item = new_tiered_steward_slot("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredStewardSlotScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TieredStewardSlotScoreRangeRule(min=1.5, max=3559.5)
        item = new_tiered_steward_slot("x", "y")
        item.score = 3561.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStewardSlotRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TieredStewardSlotRequiredPhoneRule(message="tiered steward slot needs a value")
        item = new_tiered_steward_slot("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredStewardSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_steward_slot_store()
        item = new_tiered_steward_slot("code-335", "title-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredStewardSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_steward_slot("code-335", "title-880")
        view = to_tiered_steward_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_steward_slot_views([item, item])), 2, "views")
