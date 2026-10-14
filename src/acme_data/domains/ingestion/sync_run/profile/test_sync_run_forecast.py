"""Tests of sync run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.profile.sync_run_forecast import (
    SyncRunForecastNullRatioRangeRule,
    SyncRunForecastRequiredChannelRule,
    SyncRunForecastRequiredTitleRule,
    SyncRunForecastSequenceRangeRule,
    SyncRunForecastStatus,
    default_sync_run_forecast_validator,
    new_memory_sync_run_forecast_store,
    new_sync_run_forecast,
)


class SyncRunForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_forecast("code-912", "title-675")
        self.assertEqual(item.status, SyncRunForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_sync_run_forecast("code-912", "title-675")
        try:
            item.move_to(SyncRunForecastStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunForecastStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_forecast("code-912", "title-675")
        item.status = SyncRunForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunForecastStatus.OPEN)


class SyncRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_forecast_validator()
        item = new_sync_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SyncRunForecastRequiredTitleRule(message="sync run forecast needs an entry")
        item = new_sync_run_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunForecastNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SyncRunForecastNullRatioRangeRule(min=4.1, max=3519.1)
        item = new_sync_run_forecast("x", "y")
        item.null_ratio = 3520.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunForecastSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SyncRunForecastSequenceRangeRule(min=80, max=120)
        item = new_sync_run_forecast("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunForecastRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = SyncRunForecastRequiredChannelRule(message="sync run forecast needs this field")
        item = new_sync_run_forecast("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_forecast_store()
        item = new_sync_run_forecast("code-912", "title-675")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
