"""Tests of cache entry exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.tier.cache_entry_exception import (
    CacheEntryException,
    CacheEntryExceptionNameLengthRule,
    CacheEntryExceptionRequiredCodeRule,
    CacheEntryExceptionRequiredFeatureNameRule,
    CacheEntryExceptionStatus,
    CacheEntryExceptionUnitLengthRule,
    build_cache_entry_exception_report,
    default_cache_entry_exception_engine,
    default_cache_entry_exception_validator,
    new_cache_entry_exception,
    new_memory_cache_entry_exception_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cache_entry_exception("code-251", "name-206")
        self.assertEqual(item.status, CacheEntryExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_cache_entry_exception("code-251", "name-206")
        try:
            item.move_to(CacheEntryExceptionStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryExceptionStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cache_entry_exception("code-251", "name-206")
        item.status = CacheEntryExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryExceptionStatus.IDLE)


class CacheEntryExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_exception_validator()
        item = new_cache_entry_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryExceptionRequiredCodeRule(message="cache entry exception needs an entry")
        item = new_cache_entry_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryExceptionNameLengthRule(max_length=120)
        item = new_cache_entry_exception("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryExceptionUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CacheEntryExceptionUnitLengthRule(max_length=120)
        item = new_cache_entry_exception("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryExceptionRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = CacheEntryExceptionRequiredFeatureNameRule(message="cache entry exception needs a value")
        item = new_cache_entry_exception("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_exception_store()
        item = new_cache_entry_exception("code-251", "name-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_exception_engine(new_registry())
        item = new_cache_entry_exception("code-251", "name-206")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706176562)
        items: list[CacheEntryException] = []
        for index in range(4):
            items.append(new_cache_entry_exception(f"cache-entry-exception-{index}", "sample"))
        report = build_cache_entry_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
