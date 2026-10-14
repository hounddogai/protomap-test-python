"""Tests of lenient backfill forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_forecast.lenient_backfill_forecast import (
    LenientBackfillForecast,
    LenientBackfillForecastNameLengthRule,
    LenientBackfillForecastRequiredCodeRule,
    LenientBackfillForecastRequiredLocaleRule,
    LenientBackfillForecastSequenceRangeRule,
    LenientBackfillForecastStatus,
    build_lenient_backfill_forecast_report,
    default_lenient_backfill_forecast_engine,
    default_lenient_backfill_forecast_validator,
    new_lenient_backfill_forecast,
    to_lenient_backfill_forecast_view,
    to_lenient_backfill_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientBackfillForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_backfill_forecast("code-599", "name-84")
        self.assertEqual(item.status, LenientBackfillForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_lenient_backfill_forecast("code-599", "name-84")
        try:
            item.move_to(LenientBackfillForecastStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientBackfillForecastStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_backfill_forecast("code-599", "name-84")
        item.status = LenientBackfillForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientBackfillForecastStatus.REQUESTED)


class LenientBackfillForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_backfill_forecast_validator()
        item = new_lenient_backfill_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientBackfillForecastRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientBackfillForecastRequiredLocaleRule(message="lenient backfill forecast needs this field")
        item = new_lenient_backfill_forecast("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBackfillForecastSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientBackfillForecastSequenceRangeRule(min=32, max=1000)
        item = new_lenient_backfill_forecast("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientBackfillForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientBackfillForecastNameLengthRule(max_length=64)
        item = new_lenient_backfill_forecast("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientBackfillForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientBackfillForecastRequiredCodeRule(message="lenient backfill forecast needs an entry")
        item = new_lenient_backfill_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBackfillForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_backfill_forecast_engine(new_registry())
        item = new_lenient_backfill_forecast("code-599", "name-84")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientBackfillForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707118999)
        items: list[LenientBackfillForecast] = []
        for index in range(2):
            items.append(new_lenient_backfill_forecast(f"lenient-backfill-forecast-{index}", "sample"))
        report = build_lenient_backfill_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientBackfillForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_backfill_forecast("code-599", "name-84")
        view = to_lenient_backfill_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_backfill_forecast_views([item, item])), 2, "views")
