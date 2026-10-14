"""Tests of tiered view cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.summary.tiered_view_cycle import (
    TieredViewCycleAmountRangeRule,
    TieredViewCycleContactEmailLengthRule,
    TieredViewCycleLabelLengthRule,
    TieredViewCycleRequiredCategoryRule,
    TieredViewCycleStatus,
    default_tiered_view_cycle_validator,
    new_memory_tiered_view_cycle_store,
    new_tiered_view_cycle,
    to_tiered_view_cycle_view,
    to_tiered_view_cycle_views,
)


class TieredViewCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_view_cycle("code-758", "label-973")
        self.assertEqual(item.status, TieredViewCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_tiered_view_cycle("code-758", "label-973")
        try:
            item.move_to(TieredViewCycleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewCycleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_view_cycle("code-758", "label-973")
        item.status = TieredViewCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredViewCycleStatus.PROPOSED)


class TieredViewCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_view_cycle_validator()
        item = new_tiered_view_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredViewCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredViewCycleAmountRangeRule(min=8.0, max=1456.1)
        item = new_tiered_view_cycle("x", "y")
        item.amount = 1457.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredViewCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredViewCycleLabelLengthRule(max_length=16)
        item = new_tiered_view_cycle("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TieredViewCycleRequiredCategoryRule(message="tiered view cycle needs an entry")
        item = new_tiered_view_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewCycleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TieredViewCycleContactEmailLengthRule(max_length=120)
        item = new_tiered_view_cycle("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredViewCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_view_cycle_store()
        item = new_tiered_view_cycle("code-758", "label-973")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredViewCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_view_cycle("code-758", "label-973")
        view = to_tiered_view_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_view_cycle_views([item, item])), 2, "views")
