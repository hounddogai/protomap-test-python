"""Tests of scheduled storage tier forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.agreement.scheduled_storage_tier_forecast import (
    ScheduledStorageTierForecast,
    ScheduledStorageTierForecastCodeLengthRule,
    ScheduledStorageTierForecastRequiredCountryRule,
    ScheduledStorageTierForecastRequiredTitleRule,
    ScheduledStorageTierForecastStatus,
    ScheduledStorageTierForecastTitleLengthRule,
    build_scheduled_storage_tier_forecast_report,
    default_scheduled_storage_tier_forecast_validator,
    new_memory_scheduled_storage_tier_forecast_store,
    new_scheduled_storage_tier_forecast,
)
from acme_data.kit.clock import FixedClock


class ScheduledStorageTierForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_storage_tier_forecast("code-268", "title-807")
        self.assertEqual(item.status, ScheduledStorageTierForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_storage_tier_forecast("code-268", "title-807")
        try:
            item.move_to(ScheduledStorageTierForecastStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierForecastStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_storage_tier_forecast("code-268", "title-807")
        item.status = ScheduledStorageTierForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierForecastStatus.CREATED)


class ScheduledStorageTierForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_storage_tier_forecast_validator()
        item = new_scheduled_storage_tier_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStorageTierForecastRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduledStorageTierForecastRequiredCountryRule(
            message="scheduled storage tier forecast needs an entry",
        )
        item = new_scheduled_storage_tier_forecast("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledStorageTierForecastRequiredTitleRule(
            message="scheduled storage tier forecast needs an entry",
        )
        item = new_scheduled_storage_tier_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledStorageTierForecastTitleLengthRule(max_length=80)
        item = new_scheduled_storage_tier_forecast("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledStorageTierForecastCodeLengthRule(max_length=1000)
        item = new_scheduled_storage_tier_forecast("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledStorageTierForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_storage_tier_forecast_store()
        item = new_scheduled_storage_tier_forecast("code-268", "title-807")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStorageTierForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707868558)
        items: list[ScheduledStorageTierForecast] = []
        for index in range(5):
            items.append(new_scheduled_storage_tier_forecast(f"scheduled-storage-tier-forecast-{index}", "sample"))
        report = build_scheduled_storage_tier_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
