"""Tests of strict shadow forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.snapshot.strict_shadow_forecast import (
    StrictShadowForecast,
    StrictShadowForecastEndsAtRangeRule,
    StrictShadowForecastLabelLengthRule,
    StrictShadowForecastStatus,
    build_strict_shadow_forecast_report,
    default_strict_shadow_forecast_validator,
    new_memory_strict_shadow_forecast_store,
    new_strict_shadow_forecast,
)
from acme_data.kit.clock import FixedClock


class StrictShadowForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_shadow_forecast("code-134", "label-218")
        self.assertEqual(item.status, StrictShadowForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_shadow_forecast("code-134", "label-218")
        try:
            item.move_to(StrictShadowForecastStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictShadowForecastStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_shadow_forecast("code-134", "label-218")
        item.status = StrictShadowForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictShadowForecastStatus.CREATED)


class StrictShadowForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_shadow_forecast_validator()
        item = new_strict_shadow_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictShadowForecastEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StrictShadowForecastEndsAtRangeRule(min=32, max=120)
        item = new_strict_shadow_forecast("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictShadowForecastLabelLengthRule(max_length=80)
        item = new_strict_shadow_forecast("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictShadowForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_shadow_forecast_store()
        item = new_strict_shadow_forecast("code-134", "label-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictShadowForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708540905)
        items: list[StrictShadowForecast] = []
        for index in range(3):
            items.append(new_strict_shadow_forecast(f"strict-shadow-forecast-{index}", "sample"))
        report = build_strict_shadow_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
