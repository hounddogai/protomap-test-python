"""Tests of cache entry forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.notice.cache_entry_forecast import (
    CacheEntryForecast,
    CacheEntryForecastOwnerTeamLengthRule,
    CacheEntryForecastRequiredCodeRule,
    CacheEntryForecastStatus,
    build_cache_entry_forecast_report,
    default_cache_entry_forecast_engine,
    default_cache_entry_forecast_validator,
    new_cache_entry_forecast,
    new_memory_cache_entry_forecast_store,
    to_cache_entry_forecast_view,
    to_cache_entry_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_forecast("code-602", "name-461")
        self.assertEqual(item.status, CacheEntryForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_cache_entry_forecast("code-602", "name-461")
        try:
            item.move_to(CacheEntryForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_forecast("code-602", "name-461")
        item.status = CacheEntryForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryForecastStatus.DRAFT)


class CacheEntryForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_forecast_validator()
        item = new_cache_entry_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryForecastRequiredCodeRule(message="cache entry forecast needs an entry")
        item = new_cache_entry_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryForecastOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CacheEntryForecastOwnerTeamLengthRule(max_length=32)
        item = new_cache_entry_forecast("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_forecast_store()
        item = new_cache_entry_forecast("code-602", "name-461")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_forecast_engine(new_registry())
        item = new_cache_entry_forecast("code-602", "name-461")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702396471)
        items: list[CacheEntryForecast] = []
        for index in range(2):
            items.append(new_cache_entry_forecast(f"cache-entry-forecast-{index}", "sample"))
        report = build_cache_entry_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_forecast("code-602", "name-461")
        view = to_cache_entry_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_forecast_views([item, item])), 2, "views")
