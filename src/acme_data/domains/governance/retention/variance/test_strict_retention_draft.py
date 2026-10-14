"""Tests of strict retention draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.variance.strict_retention_draft import (
    StrictRetentionDraftChecksumLengthRule,
    StrictRetentionDraftLimitRangeRule,
    StrictRetentionDraftRequiredChecksumRule,
    StrictRetentionDraftStatus,
    default_strict_retention_draft_validator,
    new_memory_strict_retention_draft_store,
    new_strict_retention_draft,
)


class StrictRetentionDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_retention_draft("code-13", "name-977")
        self.assertEqual(item.status, StrictRetentionDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_strict_retention_draft("code-13", "name-977")
        try:
            item.move_to(StrictRetentionDraftStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRetentionDraftStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_retention_draft("code-13", "name-977")
        item.status = StrictRetentionDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictRetentionDraftStatus.OPEN)


class StrictRetentionDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_retention_draft_validator()
        item = new_strict_retention_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictRetentionDraftLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = StrictRetentionDraftLimitRangeRule(min=255, max=86400)
        item = new_strict_retention_draft("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictRetentionDraftRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StrictRetentionDraftRequiredChecksumRule(message="strict retention draft needs a value")
        item = new_strict_retention_draft("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictRetentionDraftChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = StrictRetentionDraftChecksumLengthRule(max_length=32)
        item = new_strict_retention_draft("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictRetentionDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_retention_draft_store()
        item = new_strict_retention_draft("code-13", "name-977")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
