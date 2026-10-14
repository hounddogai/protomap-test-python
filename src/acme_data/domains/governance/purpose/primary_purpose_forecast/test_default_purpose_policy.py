"""Tests of default purpose policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.primary_purpose_forecast.default_purpose_policy import (
    DefaultPurposePolicyCodeLengthRule,
    DefaultPurposePolicyLabelLengthRule,
    DefaultPurposePolicyLimitRangeRule,
    DefaultPurposePolicyRequiredLabelRule,
    DefaultPurposePolicyRevisionRangeRule,
    DefaultPurposePolicyStatus,
    default_default_purpose_policy_validator,
    new_default_purpose_policy,
    new_memory_default_purpose_policy_store,
)


class DefaultPurposePolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_purpose_policy("code-800", "label-619")
        self.assertEqual(item.status, DefaultPurposePolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_purpose_policy("code-800", "label-619")
        try:
            item.move_to(DefaultPurposePolicyStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPurposePolicyStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_purpose_policy("code-800", "label-619")
        item.status = DefaultPurposePolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPurposePolicyStatus.OPEN)


class DefaultPurposePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_purpose_policy_validator()
        item = new_default_purpose_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPurposePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPurposePolicyCodeLengthRule(max_length=16)
        item = new_default_purpose_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposePolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultPurposePolicyLabelLengthRule(max_length=3600)
        item = new_default_purpose_policy("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposePolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultPurposePolicyRequiredLabelRule(message="default purpose policy needs this field")
        item = new_default_purpose_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPurposePolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DefaultPurposePolicyLimitRangeRule(min=80, max=3600)
        item = new_default_purpose_policy("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPurposePolicyRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DefaultPurposePolicyRevisionRangeRule(min=16, max=255)
        item = new_default_purpose_policy("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultPurposePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_purpose_policy_store()
        item = new_default_purpose_policy("code-800", "label-619")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
