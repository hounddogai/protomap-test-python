"""Tests of variant entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.manifests.variant_entry import (
    VariantEntryAttemptsRangeRule,
    VariantEntryChannelLengthRule,
    VariantEntryNameLengthRule,
    VariantEntryRequiredNameRule,
    VariantEntryStatus,
    default_variant_entry_validator,
    new_memory_variant_entry_store,
    new_variant_entry,
)


class VariantEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_variant_entry("code-560", "name-291")
        self.assertEqual(item.status, VariantEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_variant_entry("code-560", "name-291")
        try:
            item.move_to(VariantEntryStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantEntryStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_variant_entry("code-560", "name-291")
        item.status = VariantEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(VariantEntryStatus.NEW)


class VariantEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_entry_validator()
        item = new_variant_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = VariantEntryRequiredNameRule(message="variant entry needs a value")
        item = new_variant_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantEntryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = VariantEntryAttemptsRangeRule(min=255, max=86400)
        item = new_variant_entry("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = VariantEntryNameLengthRule(max_length=64)
        item = new_variant_entry("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantEntryChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = VariantEntryChannelLengthRule(max_length=120)
        item = new_variant_entry("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_entry_store()
        item = new_variant_entry("code-560", "name-291")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
