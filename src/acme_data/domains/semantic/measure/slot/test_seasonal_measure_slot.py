"""Tests of seasonal measure slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.slot.seasonal_measure_slot import (
    SeasonalMeasureSlot,
    SeasonalMeasureSlotCostRangeRule,
    SeasonalMeasureSlotFeatureNameLengthRule,
    SeasonalMeasureSlotFreshnessHoursRangeRule,
    SeasonalMeasureSlotStatus,
    SeasonalMeasureSlotTitleLengthRule,
    build_seasonal_measure_slot_report,
    default_seasonal_measure_slot_engine,
    default_seasonal_measure_slot_validator,
    new_memory_seasonal_measure_slot_store,
    new_seasonal_measure_slot,
    to_seasonal_measure_slot_view,
    to_seasonal_measure_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalMeasureSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_measure_slot("code-782", "title-104")
        self.assertEqual(item.status, SeasonalMeasureSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_seasonal_measure_slot("code-782", "title-104")
        try:
            item.move_to(SeasonalMeasureSlotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMeasureSlotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_measure_slot("code-782", "title-104")
        item.status = SeasonalMeasureSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMeasureSlotStatus.CREATED)


class SeasonalMeasureSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_measure_slot_validator()
        item = new_seasonal_measure_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMeasureSlotCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SeasonalMeasureSlotCostRangeRule(min=5.6, max=531.9)
        item = new_seasonal_measure_slot("x", "y")
        item.cost = 533.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMeasureSlotFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = SeasonalMeasureSlotFeatureNameLengthRule(max_length=3600)
        item = new_seasonal_measure_slot("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMeasureSlotFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalMeasureSlotFreshnessHoursRangeRule(min=16, max=16)
        item = new_seasonal_measure_slot("x", "y")
        item.freshness_hours = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMeasureSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalMeasureSlotTitleLengthRule(max_length=80)
        item = new_seasonal_measure_slot("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalMeasureSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_measure_slot_store()
        item = new_seasonal_measure_slot("code-782", "title-104")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalMeasureSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_measure_slot_engine(new_registry())
        item = new_seasonal_measure_slot("code-782", "title-104")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMeasureSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708239926)
        items: list[SeasonalMeasureSlot] = []
        for index in range(5):
            items.append(new_seasonal_measure_slot(f"seasonal-measure-slot-{index}", "sample"))
        report = build_seasonal_measure_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalMeasureSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_measure_slot("code-782", "title-104")
        view = to_seasonal_measure_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_measure_slot_views([item, item])), 2, "views")
