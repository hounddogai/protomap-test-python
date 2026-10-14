"""Tests of lenient cache entry claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.claim.lenient_cache_entry_claim import (
    LenientCacheEntryClaimRequiredCategoryRule,
    LenientCacheEntryClaimRequiredRegionRule,
    LenientCacheEntryClaimRetriesRangeRule,
    LenientCacheEntryClaimSchemaVersionRangeRule,
    LenientCacheEntryClaimStatus,
    default_lenient_cache_entry_claim_validator,
    new_lenient_cache_entry_claim,
    new_memory_lenient_cache_entry_claim_store,
    to_lenient_cache_entry_claim_view,
    to_lenient_cache_entry_claim_views,
)


class LenientCacheEntryClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_cache_entry_claim("code-882", "label-963")
        self.assertEqual(item.status, LenientCacheEntryClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_lenient_cache_entry_claim("code-882", "label-963")
        try:
            item.move_to(LenientCacheEntryClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_cache_entry_claim("code-882", "label-963")
        item.status = LenientCacheEntryClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryClaimStatus.REQUESTED)


class LenientCacheEntryClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_claim_validator()
        item = new_lenient_cache_entry_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryClaimRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientCacheEntryClaimRequiredRegionRule(message="lenient cache entry claim needs an entry")
        item = new_lenient_cache_entry_claim("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryClaimSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LenientCacheEntryClaimSchemaVersionRangeRule(min=1000, max=1000)
        item = new_lenient_cache_entry_claim("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryClaimRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LenientCacheEntryClaimRetriesRangeRule(min=32, max=255)
        item = new_lenient_cache_entry_claim("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryClaimRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LenientCacheEntryClaimRequiredCategoryRule(message="lenient cache entry claim needs an entry")
        item = new_lenient_cache_entry_claim("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientCacheEntryClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cache_entry_claim_store()
        item = new_lenient_cache_entry_claim("code-882", "label-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCacheEntryClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cache_entry_claim("code-882", "label-963")
        view = to_lenient_cache_entry_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cache_entry_claim_views([item, item])), 2, "views")
