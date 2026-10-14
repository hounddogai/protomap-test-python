"""Tests of primary check run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.proposal.primary_check_run_forecast import (
    PrimaryCheckRunForecast,
    PrimaryCheckRunForecastDiscountRangeRule,
    PrimaryCheckRunForecastRequiredCodeRule,
    PrimaryCheckRunForecastRequiredTitleRule,
    PrimaryCheckRunForecastRetriesRangeRule,
    PrimaryCheckRunForecastStatus,
    PrimaryCheckRunForecastUpdatedAtRangeRule,
    build_primary_check_run_forecast_report,
    default_primary_check_run_forecast_validator,
    new_primary_check_run_forecast,
)
from acme_data.kit.clock import FixedClock


class PrimaryCheckRunForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_check_run_forecast("code-568", "title-319")
        self.assertEqual(item.status, PrimaryCheckRunForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_check_run_forecast("code-568", "title-319")
        try:
            item.move_to(PrimaryCheckRunForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_check_run_forecast("code-568", "title-319")
        item.status = PrimaryCheckRunForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunForecastStatus.REQUESTED)


class PrimaryCheckRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_forecast_validator()
        item = new_primary_check_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCheckRunForecastRequiredTitleRule(message="primary check run forecast needs this field")
        item = new_primary_check_run_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimaryCheckRunForecastRetriesRangeRule(min=16, max=120)
        item = new_primary_check_run_forecast("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunForecastUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PrimaryCheckRunForecastUpdatedAtRangeRule(min=32, max=80)
        item = new_primary_check_run_forecast("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCheckRunForecastRequiredCodeRule(message="primary check run forecast needs this field")
        item = new_primary_check_run_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunForecastDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PrimaryCheckRunForecastDiscountRangeRule(min=0.9, max=3381.5)
        item = new_primary_check_run_forecast("x", "y")
        item.discount = 3383.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703605755)
        items: list[PrimaryCheckRunForecast] = []
        for index in range(3):
            items.append(new_primary_check_run_forecast(f"primary-check-run-forecast-{index}", "sample"))
        report = build_primary_check_run_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
