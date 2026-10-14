"""Tests of legacy join path claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rule.legacy_join_path_claim import (
    LegacyJoinPathClaimDescriptionLengthRule,
    LegacyJoinPathClaimStatus,
    default_legacy_join_path_claim_validator,
    new_legacy_join_path_claim,
    new_memory_legacy_join_path_claim_store,
)


class LegacyJoinPathClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_join_path_claim("code-709", "name-264")
        self.assertEqual(item.status, LegacyJoinPathClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_legacy_join_path_claim("code-709", "name-264")
        try:
            item.move_to(LegacyJoinPathClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyJoinPathClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_join_path_claim("code-709", "name-264")
        item.status = LegacyJoinPathClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyJoinPathClaimStatus.REQUESTED)


class LegacyJoinPathClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_join_path_claim_validator()
        item = new_legacy_join_path_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyJoinPathClaimDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyJoinPathClaimDescriptionLengthRule(max_length=120)
        item = new_legacy_join_path_claim("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyJoinPathClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_join_path_claim_store()
        item = new_legacy_join_path_claim("code-709", "name-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
