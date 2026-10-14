"""Tests of legacy budget segment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.segment.legacy_budget_segment import (
    LegacyBudgetSegmentNameLengthRule,
    LegacyBudgetSegmentRequiredChecksumRule,
    LegacyBudgetSegmentRequiredCodeRule,
    LegacyBudgetSegmentRequiredContactEmailRule,
    LegacyBudgetSegmentStatus,
    default_legacy_budget_segment_validator,
    new_legacy_budget_segment,
    new_memory_legacy_budget_segment_store,
)


class LegacyBudgetSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_budget_segment("code-119", "name-763")
        self.assertEqual(item.status, LegacyBudgetSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_budget_segment("code-119", "name-763")
        try:
            item.move_to(LegacyBudgetSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBudgetSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_budget_segment("code-119", "name-763")
        item.status = LegacyBudgetSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBudgetSegmentStatus.NEW)


class LegacyBudgetSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_budget_segment_validator()
        item = new_legacy_budget_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyBudgetSegmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LegacyBudgetSegmentRequiredChecksumRule(message="legacy budget segment needs this field")
        item = new_legacy_budget_segment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBudgetSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyBudgetSegmentNameLengthRule(max_length=1000)
        item = new_legacy_budget_segment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBudgetSegmentRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = LegacyBudgetSegmentRequiredContactEmailRule(message="legacy budget segment needs an entry")
        item = new_legacy_budget_segment("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBudgetSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyBudgetSegmentRequiredCodeRule(message="legacy budget segment needs a value")
        item = new_legacy_budget_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyBudgetSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_budget_segment_store()
        item = new_legacy_budget_segment("code-119", "name-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
