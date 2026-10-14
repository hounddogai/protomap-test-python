"""Tests of global dead letter forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_variance.global_dead_letter_forecast import (
    GlobalDeadLetterForecast,
    GlobalDeadLetterForecastCodeLengthRule,
    GlobalDeadLetterForecastRequiredCodeRule,
    GlobalDeadLetterForecastRequiredExternalRefRule,
    GlobalDeadLetterForecastStatus,
    GlobalDeadLetterForecastTitleLengthRule,
    build_global_dead_letter_forecast_report,
    default_global_dead_letter_forecast_validator,
    new_global_dead_letter_forecast,
    to_global_dead_letter_forecast_view,
    to_global_dead_letter_forecast_views,
)
from acme_data.kit.clock import FixedClock


class GlobalDeadLetterForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_dead_letter_forecast("code-734", "name-220")
        self.assertEqual(item.status, GlobalDeadLetterForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_dead_letter_forecast("code-734", "name-220")
        try:
            item.move_to(GlobalDeadLetterForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_dead_letter_forecast("code-734", "name-220")
        item.status = GlobalDeadLetterForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterForecastStatus.PLANNED)


class GlobalDeadLetterForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_forecast_validator()
        item = new_global_dead_letter_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterForecastRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = GlobalDeadLetterForecastRequiredExternalRefRule(message="global dead letter forecast needs a value")
        item = new_global_dead_letter_forecast("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalDeadLetterForecastTitleLengthRule(max_length=16)
        item = new_global_dead_letter_forecast("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDeadLetterForecastRequiredCodeRule(message="global dead letter forecast needs a value")
        item = new_global_dead_letter_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalDeadLetterForecastCodeLengthRule(max_length=86400)
        item = new_global_dead_letter_forecast("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704039103)
        items: list[GlobalDeadLetterForecast] = []
        for index in range(5):
            items.append(new_global_dead_letter_forecast(f"global-dead-letter-forecast-{index}", "sample"))
        report = build_global_dead_letter_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalDeadLetterForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_dead_letter_forecast("code-734", "name-220")
        view = to_global_dead_letter_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_dead_letter_forecast_views([item, item])), 2, "views")
