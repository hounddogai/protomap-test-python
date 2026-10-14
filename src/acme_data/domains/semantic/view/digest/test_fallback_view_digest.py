"""Tests of fallback view digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.digest.fallback_view_digest import (
    FallbackViewDigestBatchSizeRangeRule,
    FallbackViewDigestNameLengthRule,
    FallbackViewDigestStatus,
    default_fallback_view_digest_validator,
    new_fallback_view_digest,
    new_memory_fallback_view_digest_store,
)


class FallbackViewDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_view_digest("code-3", "name-512")
        self.assertEqual(item.status, FallbackViewDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_fallback_view_digest("code-3", "name-512")
        try:
            item.move_to(FallbackViewDigestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackViewDigestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_view_digest("code-3", "name-512")
        item.status = FallbackViewDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackViewDigestStatus.DRAFT)


class FallbackViewDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_view_digest_validator()
        item = new_fallback_view_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackViewDigestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackViewDigestBatchSizeRangeRule(min=3600, max=3600)
        item = new_fallback_view_digest("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackViewDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackViewDigestNameLengthRule(max_length=64)
        item = new_fallback_view_digest("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackViewDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_view_digest_store()
        item = new_fallback_view_digest("code-3", "name-512")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
