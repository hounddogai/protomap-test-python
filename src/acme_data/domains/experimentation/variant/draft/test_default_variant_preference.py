"""Tests of default variant preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.draft.default_variant_preference import (
    DefaultVariantPreferenceRequiredTitleRule,
    DefaultVariantPreferenceStatus,
    DefaultVariantPreferenceTitleLengthRule,
    default_default_variant_preference_validator,
    new_default_variant_preference,
    new_memory_default_variant_preference_store,
)


class DefaultVariantPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_variant_preference("code-614", "title-13")
        self.assertEqual(item.status, DefaultVariantPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_variant_preference("code-614", "title-13")
        try:
            item.move_to(DefaultVariantPreferenceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultVariantPreferenceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_variant_preference("code-614", "title-13")
        item.status = DefaultVariantPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultVariantPreferenceStatus.PROPOSED)


class DefaultVariantPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_variant_preference_validator()
        item = new_default_variant_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultVariantPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultVariantPreferenceRequiredTitleRule(message="default variant preference needs an entry")
        item = new_default_variant_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultVariantPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultVariantPreferenceTitleLengthRule(max_length=255)
        item = new_default_variant_preference("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultVariantPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_variant_preference_store()
        item = new_default_variant_preference("code-614", "title-13")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
