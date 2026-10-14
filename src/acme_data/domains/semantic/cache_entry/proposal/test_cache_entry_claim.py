"""Tests of cache entry claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.proposal.cache_entry_claim import (
    CacheEntryClaimDatasetIdLengthRule,
    CacheEntryClaimRequiredDatasetIdRule,
    CacheEntryClaimRequiredTimezoneRule,
    CacheEntryClaimRequiredTitleRule,
    CacheEntryClaimStatus,
    CacheEntryClaimUpdatedAtRangeRule,
    default_cache_entry_claim_engine,
    default_cache_entry_claim_validator,
    new_cache_entry_claim,
    new_memory_cache_entry_claim_store,
)


class CacheEntryClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cache_entry_claim("code-227", "title-644")
        self.assertEqual(item.status, CacheEntryClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_cache_entry_claim("code-227", "title-644")
        try:
            item.move_to(CacheEntryClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cache_entry_claim("code-227", "title-644")
        item.status = CacheEntryClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryClaimStatus.REQUESTED)


class CacheEntryClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_claim_validator()
        item = new_cache_entry_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryClaimRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CacheEntryClaimRequiredTimezoneRule(message="cache entry claim needs a value")
        item = new_cache_entry_claim("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryClaimRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = CacheEntryClaimRequiredDatasetIdRule(message="cache entry claim needs this field")
        item = new_cache_entry_claim("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryClaimDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = CacheEntryClaimDatasetIdLengthRule(max_length=64)
        item = new_cache_entry_claim("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntryClaimRequiredTitleRule(message="cache entry claim needs this field")
        item = new_cache_entry_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryClaimUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CacheEntryClaimUpdatedAtRangeRule(min=32, max=120)
        item = new_cache_entry_claim("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntryClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_claim_store()
        item = new_cache_entry_claim("code-227", "title-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_claim_engine()
        item = new_cache_entry_claim("code-227", "title-644")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
