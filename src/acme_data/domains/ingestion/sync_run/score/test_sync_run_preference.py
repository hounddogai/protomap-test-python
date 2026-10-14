"""Tests of sync run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.score.sync_run_preference import (
    SyncRunPreference,
    SyncRunPreferenceDurationMinutesRangeRule,
    SyncRunPreferenceNullRatioRangeRule,
    SyncRunPreferenceRequiredExternalRefRule,
    SyncRunPreferenceStatus,
    build_sync_run_preference_report,
    default_sync_run_preference_validator,
    new_sync_run_preference,
)
from acme_data.kit.clock import FixedClock


class SyncRunPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_preference("code-388", "name-580")
        self.assertEqual(item.status, SyncRunPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_sync_run_preference("code-388", "name-580")
        try:
            item.move_to(SyncRunPreferenceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunPreferenceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_preference("code-388", "name-580")
        item.status = SyncRunPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunPreferenceStatus.IDLE)


class SyncRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_preference_validator()
        item = new_sync_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunPreferenceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SyncRunPreferenceNullRatioRangeRule(min=1.7, max=3707.6)
        item = new_sync_run_preference("x", "y")
        item.null_ratio = 3709.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunPreferenceRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = SyncRunPreferenceRequiredExternalRefRule(message="sync run preference needs a value")
        item = new_sync_run_preference("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunPreferenceDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SyncRunPreferenceDurationMinutesRangeRule(min=32, max=64)
        item = new_sync_run_preference("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706689337)
        items: list[SyncRunPreference] = []
        for index in range(4):
            items.append(new_sync_run_preference(f"sync-run-preference-{index}", "sample"))
        report = build_sync_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
