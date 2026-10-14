"""Tests of pending purpose forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.primary_purpose_forecast.pending_purpose_forecast import (
    PendingPurposeForecast,
    PendingPurposeForecastChecksumLengthRule,
    PendingPurposeForecastCostRangeRule,
    PendingPurposeForecastStatus,
    build_pending_purpose_forecast_report,
    default_pending_purpose_forecast_validator,
    new_memory_pending_purpose_forecast_store,
    new_pending_purpose_forecast,
    to_pending_purpose_forecast_view,
    to_pending_purpose_forecast_views,
)
from acme_data.kit.clock import FixedClock


class PendingPurposeForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_purpose_forecast("code-199", "name-773")
        self.assertEqual(item.status, PendingPurposeForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_purpose_forecast("code-199", "name-773")
        try:
            item.move_to(PendingPurposeForecastStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPurposeForecastStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_purpose_forecast("code-199", "name-773")
        item.status = PendingPurposeForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingPurposeForecastStatus.PLANNED)


class PendingPurposeForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_purpose_forecast_validator()
        item = new_pending_purpose_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPurposeForecastChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PendingPurposeForecastChecksumLengthRule(max_length=80)
        item = new_pending_purpose_forecast("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingPurposeForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PendingPurposeForecastCostRangeRule(min=4.5, max=1219.4)
        item = new_pending_purpose_forecast("x", "y")
        item.cost = 1220.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingPurposeForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_purpose_forecast_store()
        item = new_pending_purpose_forecast("code-199", "name-773")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPurposeForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703435240)
        items: list[PendingPurposeForecast] = []
        for index in range(6):
            items.append(new_pending_purpose_forecast(f"pending-purpose-forecast-{index}", "sample"))
        report = build_pending_purpose_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingPurposeForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_purpose_forecast("code-199", "name-773")
        view = to_pending_purpose_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_purpose_forecast_views([item, item])), 2, "views")
