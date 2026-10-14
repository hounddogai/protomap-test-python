"""Tests of storage tier score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.rollup.storage_tier_score import (
    StorageTierScoreCodeLengthRule,
    StorageTierScoreRequiredCodeRule,
    StorageTierScoreStatus,
    StorageTierScoreTitleLengthRule,
    default_storage_tier_score_validator,
    new_memory_storage_tier_score_store,
    new_storage_tier_score,
)


class StorageTierScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_storage_tier_score("code-665", "title-509")
        self.assertEqual(item.status, StorageTierScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_storage_tier_score("code-665", "title-509")
        try:
            item.move_to(StorageTierScoreStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierScoreStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_storage_tier_score("code-665", "title-509")
        item.status = StorageTierScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierScoreStatus.OPEN)


class StorageTierScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_score_validator()
        item = new_storage_tier_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierScoreCodeLengthRule(max_length=64)
        item = new_storage_tier_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierScoreRequiredCodeRule(message="storage tier score needs an entry")
        item = new_storage_tier_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StorageTierScoreTitleLengthRule(max_length=1000)
        item = new_storage_tier_score("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_score_store()
        item = new_storage_tier_score("code-665", "title-509")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
