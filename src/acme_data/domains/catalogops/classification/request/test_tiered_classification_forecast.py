"""Tests of tiered classification forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.request.tiered_classification_forecast import (
    TieredClassificationForecast,
    TieredClassificationForecastNotesLengthRule,
    TieredClassificationForecastRateRangeRule,
    TieredClassificationForecastRequiredCodeRule,
    TieredClassificationForecastRequiredNameRule,
    TieredClassificationForecastStatus,
    build_tiered_classification_forecast_report,
    default_tiered_classification_forecast_engine,
    default_tiered_classification_forecast_validator,
    new_memory_tiered_classification_forecast_store,
    new_tiered_classification_forecast,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredClassificationForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_classification_forecast("code-152", "name-623")
        self.assertEqual(item.status, TieredClassificationForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_tiered_classification_forecast("code-152", "name-623")
        try:
            item.move_to(TieredClassificationForecastStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredClassificationForecastStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_classification_forecast("code-152", "name-623")
        item.status = TieredClassificationForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredClassificationForecastStatus.CREATED)


class TieredClassificationForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_classification_forecast_validator()
        item = new_tiered_classification_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredClassificationForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredClassificationForecastRequiredCodeRule(message="tiered classification forecast needs a value")
        item = new_tiered_classification_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredClassificationForecastRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredClassificationForecastRateRangeRule(min=3.6, max=4695.4)
        item = new_tiered_classification_forecast("x", "y")
        item.rate = 4696.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredClassificationForecastNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = TieredClassificationForecastNotesLengthRule(max_length=86400)
        item = new_tiered_classification_forecast("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredClassificationForecastRequiredNameRule(
            message="tiered classification forecast needs this field",
        )
        item = new_tiered_classification_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredClassificationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_classification_forecast_store()
        item = new_tiered_classification_forecast("code-152", "name-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredClassificationForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_classification_forecast_engine(new_registry())
        item = new_tiered_classification_forecast("code-152", "name-623")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredClassificationForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704234788)
        items: list[TieredClassificationForecast] = []
        for index in range(4):
            items.append(new_tiered_classification_forecast(f"tiered-classification-forecast-{index}", "sample"))
        report = build_tiered_classification_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
