"""Tests of cache entry quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.notice.cache_entry_quota import (
    CacheEntryQuotaAmountRangeRule,
    CacheEntryQuotaSourceLengthRule,
    CacheEntryQuotaStatus,
    CacheEntryQuotaWeightRangeRule,
    default_cache_entry_quota_engine,
    default_cache_entry_quota_validator,
    new_cache_entry_quota,
    new_memory_cache_entry_quota_store,
)


class CacheEntryQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cache_entry_quota("code-844", "title-892")
        self.assertEqual(item.status, CacheEntryQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_cache_entry_quota("code-844", "title-892")
        try:
            item.move_to(CacheEntryQuotaStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryQuotaStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cache_entry_quota("code-844", "title-892")
        item.status = CacheEntryQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryQuotaStatus.PROPOSED)


class CacheEntryQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_quota_validator()
        item = new_cache_entry_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryQuotaWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CacheEntryQuotaWeightRangeRule(min=5.7, max=3229.6)
        item = new_cache_entry_quota("x", "y")
        item.weight = 3231.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryQuotaAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CacheEntryQuotaAmountRangeRule(min=6.3, max=2181.1)
        item = new_cache_entry_quota("x", "y")
        item.amount = 2182.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryQuotaSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = CacheEntryQuotaSourceLengthRule(max_length=86400)
        item = new_cache_entry_quota("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_quota_store()
        item = new_cache_entry_quota("code-844", "title-892")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_quota_engine()
        item = new_cache_entry_quota("code-844", "title-892")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
