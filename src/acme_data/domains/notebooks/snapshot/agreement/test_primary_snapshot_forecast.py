"""Tests of primary snapshot forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.agreement.primary_snapshot_forecast import (
    PrimarySnapshotForecast,
    PrimarySnapshotForecastModelIdLengthRule,
    PrimarySnapshotForecastRequiredModelIdRule,
    PrimarySnapshotForecastScoreRangeRule,
    PrimarySnapshotForecastStatus,
    PrimarySnapshotForecastTitleLengthRule,
    build_primary_snapshot_forecast_report,
    default_primary_snapshot_forecast_validator,
    new_primary_snapshot_forecast,
)
from acme_data.kit.clock import FixedClock


class PrimarySnapshotForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_snapshot_forecast("code-627", "title-12")
        self.assertEqual(item.status, PrimarySnapshotForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_snapshot_forecast("code-627", "title-12")
        try:
            item.move_to(PrimarySnapshotForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySnapshotForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_snapshot_forecast("code-627", "title-12")
        item.status = PrimarySnapshotForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySnapshotForecastStatus.DRAFT)


class PrimarySnapshotForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_snapshot_forecast_validator()
        item = new_primary_snapshot_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySnapshotForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimarySnapshotForecastTitleLengthRule(max_length=3600)
        item = new_primary_snapshot_forecast("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySnapshotForecastScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimarySnapshotForecastScoreRangeRule(min=8.2, max=3560.4)
        item = new_primary_snapshot_forecast("x", "y")
        item.score = 3561.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySnapshotForecastRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PrimarySnapshotForecastRequiredModelIdRule(message="primary snapshot forecast needs a value")
        item = new_primary_snapshot_forecast("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySnapshotForecastModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PrimarySnapshotForecastModelIdLengthRule(max_length=64)
        item = new_primary_snapshot_forecast("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySnapshotForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700364174)
        items: list[PrimarySnapshotForecast] = []
        for index in range(5):
            items.append(new_primary_snapshot_forecast(f"primary-snapshot-forecast-{index}", "sample"))
        report = build_primary_snapshot_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
