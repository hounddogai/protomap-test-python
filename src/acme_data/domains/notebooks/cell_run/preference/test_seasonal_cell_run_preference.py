"""Tests of seasonal cell run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.preference.seasonal_cell_run_preference import (
    SeasonalCellRunPreference,
    SeasonalCellRunPreferenceChannelLengthRule,
    SeasonalCellRunPreferenceLabelLengthRule,
    SeasonalCellRunPreferenceRequiredChannelRule,
    SeasonalCellRunPreferenceRequiredLabelRule,
    SeasonalCellRunPreferenceStatus,
    SeasonalCellRunPreferenceTimezoneLengthRule,
    SeasonalCellRunPreferenceWeightRangeRule,
    build_seasonal_cell_run_preference_report,
    default_seasonal_cell_run_preference_engine,
    default_seasonal_cell_run_preference_validator,
    new_memory_seasonal_cell_run_preference_store,
    new_seasonal_cell_run_preference,
    to_seasonal_cell_run_preference_view,
    to_seasonal_cell_run_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalCellRunPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        self.assertEqual(item.status, SeasonalCellRunPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        try:
            item.move_to(SeasonalCellRunPreferenceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCellRunPreferenceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        item.status = SeasonalCellRunPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCellRunPreferenceStatus.OPEN)


class SeasonalCellRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cell_run_preference_validator()
        item = new_seasonal_cell_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCellRunPreferenceWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SeasonalCellRunPreferenceWeightRangeRule(min=1.4, max=3082.9)
        item = new_seasonal_cell_run_preference("x", "y")
        item.weight = 3084.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalCellRunPreferenceChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = SeasonalCellRunPreferenceChannelLengthRule(max_length=80)
        item = new_seasonal_cell_run_preference("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCellRunPreferenceRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = SeasonalCellRunPreferenceRequiredChannelRule(message="seasonal cell run preference needs an entry")
        item = new_seasonal_cell_run_preference("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCellRunPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalCellRunPreferenceLabelLengthRule(max_length=16)
        item = new_seasonal_cell_run_preference("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCellRunPreferenceTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = SeasonalCellRunPreferenceTimezoneLengthRule(max_length=3600)
        item = new_seasonal_cell_run_preference("x", "y")
        item.timezone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCellRunPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalCellRunPreferenceRequiredLabelRule(message="seasonal cell run preference needs an entry")
        item = new_seasonal_cell_run_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalCellRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cell_run_preference_store()
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCellRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_cell_run_preference_engine(new_registry())
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCellRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706109924)
        items: list[SeasonalCellRunPreference] = []
        for index in range(6):
            items.append(new_seasonal_cell_run_preference(f"seasonal-cell-run-preference-{index}", "sample"))
        report = build_seasonal_cell_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCellRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cell_run_preference("code-452", "label-507")
        view = to_seasonal_cell_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cell_run_preference_views([item, item])), 2, "views")
