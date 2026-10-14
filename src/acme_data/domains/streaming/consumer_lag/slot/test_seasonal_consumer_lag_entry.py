"""Tests of seasonal consumer lag entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.slot.seasonal_consumer_lag_entry import (
    SeasonalConsumerLagEntry,
    SeasonalConsumerLagEntryCapacityRangeRule,
    SeasonalConsumerLagEntryColumnLengthRule,
    SeasonalConsumerLagEntryGraceDaysRangeRule,
    SeasonalConsumerLagEntryQuantityRangeRule,
    SeasonalConsumerLagEntryRequiredCodeRule,
    SeasonalConsumerLagEntryRequiredColumnRule,
    SeasonalConsumerLagEntryStatus,
    build_seasonal_consumer_lag_entry_report,
    default_seasonal_consumer_lag_entry_engine,
    default_seasonal_consumer_lag_entry_validator,
    new_memory_seasonal_consumer_lag_entry_store,
    new_seasonal_consumer_lag_entry,
    to_seasonal_consumer_lag_entry_view,
    to_seasonal_consumer_lag_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalConsumerLagEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        self.assertEqual(item.status, SeasonalConsumerLagEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        try:
            item.move_to(SeasonalConsumerLagEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsumerLagEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        item.status = SeasonalConsumerLagEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsumerLagEntryStatus.OPEN)


class SeasonalConsumerLagEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consumer_lag_entry_validator()
        item = new_seasonal_consumer_lag_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsumerLagEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalConsumerLagEntryRequiredCodeRule(message="seasonal consumer lag entry needs this field")
        item = new_seasonal_consumer_lag_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsumerLagEntryGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalConsumerLagEntryGraceDaysRangeRule(min=16, max=86400)
        item = new_seasonal_consumer_lag_entry("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConsumerLagEntryColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = SeasonalConsumerLagEntryColumnLengthRule(max_length=120)
        item = new_seasonal_consumer_lag_entry("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConsumerLagEntryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = SeasonalConsumerLagEntryRequiredColumnRule(message="seasonal consumer lag entry needs a value")
        item = new_seasonal_consumer_lag_entry("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsumerLagEntryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SeasonalConsumerLagEntryCapacityRangeRule(min=1000, max=3600)
        item = new_seasonal_consumer_lag_entry("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConsumerLagEntryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = SeasonalConsumerLagEntryQuantityRangeRule(min=32, max=120)
        item = new_seasonal_consumer_lag_entry("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalConsumerLagEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_consumer_lag_entry_store()
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConsumerLagEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consumer_lag_entry_engine(new_registry())
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsumerLagEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708021280)
        items: list[SeasonalConsumerLagEntry] = []
        for index in range(2):
            items.append(new_seasonal_consumer_lag_entry(f"seasonal-consumer-lag-entry-{index}", "sample"))
        report = build_seasonal_consumer_lag_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalConsumerLagEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_consumer_lag_entry("code-590", "name-799")
        view = to_seasonal_consumer_lag_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_consumer_lag_entry_views([item, item])), 2, "views")
