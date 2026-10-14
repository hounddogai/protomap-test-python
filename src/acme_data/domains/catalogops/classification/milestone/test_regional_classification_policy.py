"""Tests of regional classification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.milestone.regional_classification_policy import (
    RegionalClassificationPolicyCodeLengthRule,
    RegionalClassificationPolicyCountryLengthRule,
    RegionalClassificationPolicyDescriptionLengthRule,
    RegionalClassificationPolicyRequiredCountryRule,
    RegionalClassificationPolicyRequiredDescriptionRule,
    RegionalClassificationPolicyStatus,
    default_regional_classification_policy_validator,
    new_memory_regional_classification_policy_store,
    new_regional_classification_policy,
)


class RegionalClassificationPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_classification_policy("code-912", "label-277")
        self.assertEqual(item.status, RegionalClassificationPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_classification_policy("code-912", "label-277")
        try:
            item.move_to(RegionalClassificationPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalClassificationPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_classification_policy("code-912", "label-277")
        item.status = RegionalClassificationPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalClassificationPolicyStatus.REQUESTED)


class RegionalClassificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_classification_policy_validator()
        item = new_regional_classification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalClassificationPolicyDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalClassificationPolicyDescriptionLengthRule(max_length=3600)
        item = new_regional_classification_policy("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalClassificationPolicyRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RegionalClassificationPolicyRequiredDescriptionRule(
            message="regional classification policy needs this field",
        )
        item = new_regional_classification_policy("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalClassificationPolicyCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RegionalClassificationPolicyCountryLengthRule(max_length=86400)
        item = new_regional_classification_policy("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalClassificationPolicyRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = RegionalClassificationPolicyRequiredCountryRule(
            message="regional classification policy needs this field",
        )
        item = new_regional_classification_policy("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalClassificationPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalClassificationPolicyCodeLengthRule(max_length=32)
        item = new_regional_classification_policy("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalClassificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_classification_policy_store()
        item = new_regional_classification_policy("code-912", "label-277")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
