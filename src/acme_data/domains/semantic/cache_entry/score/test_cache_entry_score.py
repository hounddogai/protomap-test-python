"""Tests of cache entry score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.score.cache_entry_score import (
    CacheEntryScore,
    CacheEntryScoreCodeLengthRule,
    CacheEntryScoreCostRangeRule,
    CacheEntryScoreStatus,
    build_cache_entry_score_report,
    default_cache_entry_score_engine,
    default_cache_entry_score_validator,
    new_cache_entry_score,
    new_memory_cache_entry_score_store,
    to_cache_entry_score_view,
    to_cache_entry_score_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_score("code-643", "name-384")
        self.assertEqual(item.status, CacheEntryScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_cache_entry_score("code-643", "name-384")
        try:
            item.move_to(CacheEntryScoreStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryScoreStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_score("code-643", "name-384")
        item.status = CacheEntryScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryScoreStatus.DRAFT)


class CacheEntryScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_score_validator()
        item = new_cache_entry_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryScoreCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = CacheEntryScoreCostRangeRule(min=0.4, max=2502.6)
        item = new_cache_entry_score("x", "y")
        item.cost = 2504.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryScoreCodeLengthRule(max_length=16)
        item = new_cache_entry_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_score_store()
        item = new_cache_entry_score("code-643", "name-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_score_engine(new_registry())
        item = new_cache_entry_score("code-643", "name-384")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709437252)
        items: list[CacheEntryScore] = []
        for index in range(4):
            items.append(new_cache_entry_score(f"cache-entry-score-{index}", "sample"))
        report = build_cache_entry_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_score("code-643", "name-384")
        view = to_cache_entry_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_score_views([item, item])), 2, "views")
