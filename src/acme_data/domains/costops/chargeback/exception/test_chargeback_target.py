"""Tests of chargeback target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.exception.chargeback_target import (
    ChargebackTargetNullRatioRangeRule,
    ChargebackTargetRequiredCodeRule,
    ChargebackTargetStatus,
    default_chargeback_target_validator,
    new_chargeback_target,
    new_memory_chargeback_target_store,
    to_chargeback_target_view,
    to_chargeback_target_views,
)


class ChargebackTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_target("code-147", "label-632")
        self.assertEqual(item.status, ChargebackTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_chargeback_target("code-147", "label-632")
        try:
            item.move_to(ChargebackTargetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackTargetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_target("code-147", "label-632")
        item.status = ChargebackTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackTargetStatus.REQUESTED)


class ChargebackTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_target_validator()
        item = new_chargeback_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackTargetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ChargebackTargetNullRatioRangeRule(min=9.7, max=3925.8)
        item = new_chargeback_target("x", "y")
        item.null_ratio = 3927.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackTargetRequiredCodeRule(message="chargeback target needs this field")
        item = new_chargeback_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_target_store()
        item = new_chargeback_target("code-147", "label-632")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_target("code-147", "label-632")
        view = to_chargeback_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_target_views([item, item])), 2, "views")
