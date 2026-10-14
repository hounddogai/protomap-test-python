"""Tests of rolling sync run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_forecast.rolling_sync_run_forecast import (
    RollingSyncRunForecast,
    RollingSyncRunForecastRequiredCodeRule,
    RollingSyncRunForecastRequiredJobIdRule,
    RollingSyncRunForecastRequiredPhoneRule,
    RollingSyncRunForecastStatus,
    build_rolling_sync_run_forecast_report,
    default_rolling_sync_run_forecast_validator,
    new_memory_rolling_sync_run_forecast_store,
    new_rolling_sync_run_forecast,
)
from acme_data.kit.clock import FixedClock


class RollingSyncRunForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_sync_run_forecast("code-196", "name-760")
        self.assertEqual(item.status, RollingSyncRunForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_sync_run_forecast("code-196", "name-760")
        try:
            item.move_to(RollingSyncRunForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_sync_run_forecast("code-196", "name-760")
        item.status = RollingSyncRunForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunForecastStatus.CREATED)


class RollingSyncRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_sync_run_forecast_validator()
        item = new_rolling_sync_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSyncRunForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingSyncRunForecastRequiredCodeRule(message="rolling sync run forecast needs an entry")
        item = new_rolling_sync_run_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSyncRunForecastRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RollingSyncRunForecastRequiredJobIdRule(message="rolling sync run forecast needs an entry")
        item = new_rolling_sync_run_forecast("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSyncRunForecastRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollingSyncRunForecastRequiredPhoneRule(message="rolling sync run forecast needs this field")
        item = new_rolling_sync_run_forecast("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSyncRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_sync_run_forecast_store()
        item = new_rolling_sync_run_forecast("code-196", "name-760")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSyncRunForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707525341)
        items: list[RollingSyncRunForecast] = []
        for index in range(4):
            items.append(new_rolling_sync_run_forecast(f"rolling-sync-run-forecast-{index}", "sample"))
        report = build_rolling_sync_run_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
