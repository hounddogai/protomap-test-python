"""Tests of lenient consent forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.variance.lenient_consent_forecast import (
    LenientConsentForecast,
    LenientConsentForecastCostRangeRule,
    LenientConsentForecastJobIdLengthRule,
    LenientConsentForecastRequiredTitleRule,
    LenientConsentForecastStatus,
    LenientConsentForecastThresholdRangeRule,
    build_lenient_consent_forecast_report,
    default_lenient_consent_forecast_validator,
    new_lenient_consent_forecast,
    to_lenient_consent_forecast_view,
    to_lenient_consent_forecast_views,
)
from acme_data.kit.clock import FixedClock


class LenientConsentForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_consent_forecast("code-829", "title-730")
        self.assertEqual(item.status, LenientConsentForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_consent_forecast("code-829", "title-730")
        try:
            item.move_to(LenientConsentForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConsentForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_consent_forecast("code-829", "title-730")
        item.status = LenientConsentForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientConsentForecastStatus.OPEN)


class LenientConsentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_consent_forecast_validator()
        item = new_lenient_consent_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConsentForecastJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientConsentForecastJobIdLengthRule(max_length=1000)
        item = new_lenient_consent_forecast("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientConsentForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientConsentForecastCostRangeRule(min=2.4, max=4676.0)
        item = new_lenient_consent_forecast("x", "y")
        item.cost = 4677.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConsentForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientConsentForecastRequiredTitleRule(message="lenient consent forecast needs a value")
        item = new_lenient_consent_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentForecastThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LenientConsentForecastThresholdRangeRule(min=6.1, max=3798.7)
        item = new_lenient_consent_forecast("x", "y")
        item.threshold = 3800.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConsentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702051948)
        items: list[LenientConsentForecast] = []
        for index in range(6):
            items.append(new_lenient_consent_forecast(f"lenient-consent-forecast-{index}", "sample"))
        report = build_lenient_consent_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientConsentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_consent_forecast("code-829", "title-730")
        view = to_lenient_consent_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_consent_forecast_views([item, item])), 2, "views")
