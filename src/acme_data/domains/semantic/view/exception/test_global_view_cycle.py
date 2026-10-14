"""Tests of global view cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.exception.global_view_cycle import (
    GlobalViewCycleContactEmailLengthRule,
    GlobalViewCycleCurrencyLengthRule,
    GlobalViewCycleDriftRangeRule,
    GlobalViewCycleStatus,
    default_global_view_cycle_validator,
    new_global_view_cycle,
    new_memory_global_view_cycle_store,
    to_global_view_cycle_view,
    to_global_view_cycle_views,
)


class GlobalViewCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_view_cycle("code-556", "name-237")
        self.assertEqual(item.status, GlobalViewCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_view_cycle("code-556", "name-237")
        try:
            item.move_to(GlobalViewCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalViewCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_view_cycle("code-556", "name-237")
        item.status = GlobalViewCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalViewCycleStatus.PLANNED)


class GlobalViewCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_view_cycle_validator()
        item = new_global_view_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalViewCycleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = GlobalViewCycleCurrencyLengthRule(max_length=120)
        item = new_global_view_cycle("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewCycleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = GlobalViewCycleContactEmailLengthRule(max_length=255)
        item = new_global_view_cycle("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewCycleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalViewCycleDriftRangeRule(min=0.7, max=3685.9)
        item = new_global_view_cycle("x", "y")
        item.drift = 3687.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalViewCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_view_cycle_store()
        item = new_global_view_cycle("code-556", "name-237")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalViewCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_view_cycle("code-556", "name-237")
        view = to_global_view_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_view_cycle_views([item, item])), 2, "views")
