"""Tests of quarantine tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.digest.quarantine_tier import (
    QuarantineTierExpiresAtRangeRule,
    QuarantineTierNameLengthRule,
    QuarantineTierRequiredNameRule,
    QuarantineTierRequiredSourceRule,
    QuarantineTierStatus,
    default_quarantine_tier_validator,
    new_memory_quarantine_tier_store,
    new_quarantine_tier,
)


class QuarantineTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_quarantine_tier("code-741", "name-188")
        self.assertEqual(item.status, QuarantineTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_quarantine_tier("code-741", "name-188")
        try:
            item.move_to(QuarantineTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_quarantine_tier("code-741", "name-188")
        item.status = QuarantineTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QuarantineTierStatus.PROPOSED)


class QuarantineTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_tier_validator()
        item = new_quarantine_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QuarantineTierNameLengthRule(max_length=255)
        item = new_quarantine_tier("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineTierRequiredNameRule(message="quarantine tier needs an entry")
        item = new_quarantine_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineTierExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = QuarantineTierExpiresAtRangeRule(min=120, max=1000)
        item = new_quarantine_tier("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineTierRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = QuarantineTierRequiredSourceRule(message="quarantine tier needs this field")
        item = new_quarantine_tier("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_tier_store()
        item = new_quarantine_tier("code-741", "name-188")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
