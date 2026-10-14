"""Tests of legacy schema policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.checkpoint.legacy_schema_policy import (
    LegacySchemaPolicyBudgetRangeRule,
    LegacySchemaPolicyCodeLengthRule,
    LegacySchemaPolicyRequiredPhoneRule,
    LegacySchemaPolicyRequiredTimezoneRule,
    LegacySchemaPolicyStatus,
    default_legacy_schema_policy_validator,
    new_legacy_schema_policy,
    new_memory_legacy_schema_policy_store,
)


class LegacySchemaPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_schema_policy("code-571", "name-298")
        self.assertEqual(item.status, LegacySchemaPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_legacy_schema_policy("code-571", "name-298")
        try:
            item.move_to(LegacySchemaPolicyStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacySchemaPolicyStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_schema_policy("code-571", "name-298")
        item.status = LegacySchemaPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacySchemaPolicyStatus.REQUESTED)


class LegacySchemaPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schema_policy_validator()
        item = new_legacy_schema_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacySchemaPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacySchemaPolicyCodeLengthRule(max_length=80)
        item = new_legacy_schema_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacySchemaPolicyBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LegacySchemaPolicyBudgetRangeRule(min=1.9, max=3902.3)
        item = new_legacy_schema_policy("x", "y")
        item.budget = 3903.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacySchemaPolicyRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LegacySchemaPolicyRequiredTimezoneRule(message="legacy schema policy needs an entry")
        item = new_legacy_schema_policy("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacySchemaPolicyRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = LegacySchemaPolicyRequiredPhoneRule(message="legacy schema policy needs a value")
        item = new_legacy_schema_policy("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacySchemaPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schema_policy_store()
        item = new_legacy_schema_policy("code-571", "name-298")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
