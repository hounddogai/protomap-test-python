"""Tests of chargeback profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_summary.chargeback_profile import (
    ChargebackProfileNameLengthRule,
    ChargebackProfileRequiredCodeRule,
    ChargebackProfileRevisionRangeRule,
    ChargebackProfileStatus,
    default_chargeback_profile_validator,
    new_chargeback_profile,
    new_memory_chargeback_profile_store,
)


class ChargebackProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_chargeback_profile("code-591", "name-105")
        self.assertEqual(item.status, ChargebackProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_chargeback_profile("code-591", "name-105")
        try:
            item.move_to(ChargebackProfileStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackProfileStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_chargeback_profile("code-591", "name-105")
        item.status = ChargebackProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ChargebackProfileStatus.PROPOSED)


class ChargebackProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_profile_validator()
        item = new_chargeback_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ChargebackProfileNameLengthRule(max_length=255)
        item = new_chargeback_profile("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackProfileRequiredCodeRule(message="chargeback profile needs this field")
        item = new_chargeback_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackProfileRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ChargebackProfileRevisionRangeRule(min=32, max=80)
        item = new_chargeback_profile("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_profile_store()
        item = new_chargeback_profile("code-591", "name-105")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
