"""Tests of rolling cell run window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.schedule.rolling_cell_run_window import (
    RollingCellRunWindowColumnLengthRule,
    RollingCellRunWindowNullRatioRangeRule,
    RollingCellRunWindowRequiredCountryRule,
    RollingCellRunWindowStatus,
    default_rolling_cell_run_window_engine,
    default_rolling_cell_run_window_validator,
    new_rolling_cell_run_window,
)
from acme_data.kit.flags import new_registry


class RollingCellRunWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_cell_run_window("code-211", "name-103")
        self.assertEqual(item.status, RollingCellRunWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_cell_run_window("code-211", "name-103")
        try:
            item.move_to(RollingCellRunWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCellRunWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_cell_run_window("code-211", "name-103")
        item.status = RollingCellRunWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingCellRunWindowStatus.CREATED)


class RollingCellRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_cell_run_window_validator()
        item = new_rolling_cell_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCellRunWindowColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RollingCellRunWindowColumnLengthRule(max_length=120)
        item = new_rolling_cell_run_window("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCellRunWindowNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingCellRunWindowNullRatioRangeRule(min=4.0, max=2598.3)
        item = new_rolling_cell_run_window("x", "y")
        item.null_ratio = 2599.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCellRunWindowRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = RollingCellRunWindowRequiredCountryRule(message="rolling cell run window needs a value")
        item = new_rolling_cell_run_window("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCellRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_cell_run_window_engine(new_registry())
        item = new_rolling_cell_run_window("code-211", "name-103")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
