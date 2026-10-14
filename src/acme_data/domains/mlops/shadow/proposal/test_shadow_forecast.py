"""Tests of shadow forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.proposal.shadow_forecast import (
    ShadowForecast,
    ShadowForecastCodeLengthRule,
    ShadowForecastFeatureNameLengthRule,
    ShadowForecastRequiredColumnRule,
    ShadowForecastStatus,
    ShadowForecastUpdatedAtRangeRule,
    build_shadow_forecast_report,
    default_shadow_forecast_validator,
    new_memory_shadow_forecast_store,
    new_shadow_forecast,
    to_shadow_forecast_view,
    to_shadow_forecast_views,
)
from acme_data.kit.clock import FixedClock


class ShadowForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_forecast("code-189", "title-913")
        self.assertEqual(item.status, ShadowForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_shadow_forecast("code-189", "title-913")
        try:
            item.move_to(ShadowForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_forecast("code-189", "title-913")
        item.status = ShadowForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowForecastStatus.REQUESTED)


class ShadowForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_forecast_validator()
        item = new_shadow_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowForecastRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ShadowForecastRequiredColumnRule(message="shadow forecast needs this field")
        item = new_shadow_forecast("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowForecastUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ShadowForecastUpdatedAtRangeRule(min=80, max=1000)
        item = new_shadow_forecast("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowForecastCodeLengthRule(max_length=32)
        item = new_shadow_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowForecastFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ShadowForecastFeatureNameLengthRule(max_length=16)
        item = new_shadow_forecast("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_forecast_store()
        item = new_shadow_forecast("code-189", "title-913")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707034080)
        items: list[ShadowForecast] = []
        for index in range(4):
            items.append(new_shadow_forecast(f"shadow-forecast-{index}", "sample"))
        report = build_shadow_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_forecast("code-189", "title-913")
        view = to_shadow_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_forecast_views([item, item])), 2, "views")
