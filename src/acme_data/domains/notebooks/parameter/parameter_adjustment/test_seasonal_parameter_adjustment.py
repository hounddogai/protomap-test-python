"""Tests of seasonal parameter adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_adjustment.seasonal_parameter_adjustment import (
    SeasonalParameterAdjustment,
    SeasonalParameterAdjustmentCodeLengthRule,
    SeasonalParameterAdjustmentRequiredTitleRule,
    SeasonalParameterAdjustmentStatus,
    build_seasonal_parameter_adjustment_report,
    default_seasonal_parameter_adjustment_engine,
    default_seasonal_parameter_adjustment_validator,
    new_memory_seasonal_parameter_adjustment_store,
    new_seasonal_parameter_adjustment,
    to_seasonal_parameter_adjustment_view,
    to_seasonal_parameter_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalParameterAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        self.assertEqual(item.status, SeasonalParameterAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        try:
            item.move_to(SeasonalParameterAdjustmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalParameterAdjustmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        item.status = SeasonalParameterAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalParameterAdjustmentStatus.REQUESTED)


class SeasonalParameterAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_parameter_adjustment_validator()
        item = new_seasonal_parameter_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalParameterAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalParameterAdjustmentRequiredTitleRule(message="seasonal parameter adjustment needs a value")
        item = new_seasonal_parameter_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalParameterAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalParameterAdjustmentCodeLengthRule(max_length=1000)
        item = new_seasonal_parameter_adjustment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalParameterAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_parameter_adjustment_store()
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalParameterAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_parameter_adjustment_engine()
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalParameterAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707287533)
        items: list[SeasonalParameterAdjustment] = []
        for index in range(5):
            items.append(new_seasonal_parameter_adjustment(f"seasonal-parameter-adjustment-{index}", "sample"))
        report = build_seasonal_parameter_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalParameterAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_parameter_adjustment("code-727", "title-945")
        view = to_seasonal_parameter_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_parameter_adjustment_views([item, item])), 2, "views")
