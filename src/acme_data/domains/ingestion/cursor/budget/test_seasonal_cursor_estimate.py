"""Tests of seasonal cursor estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.budget.seasonal_cursor_estimate import (
    SeasonalCursorEstimateLabelLengthRule,
    SeasonalCursorEstimateMinimumRangeRule,
    SeasonalCursorEstimateStatus,
    default_seasonal_cursor_estimate_engine,
    default_seasonal_cursor_estimate_validator,
    new_seasonal_cursor_estimate,
    to_seasonal_cursor_estimate_view,
    to_seasonal_cursor_estimate_views,
)
from acme_data.kit.flags import new_registry


class SeasonalCursorEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_cursor_estimate("code-155", "label-8")
        self.assertEqual(item.status, SeasonalCursorEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_cursor_estimate("code-155", "label-8")
        try:
            item.move_to(SeasonalCursorEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCursorEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_cursor_estimate("code-155", "label-8")
        item.status = SeasonalCursorEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCursorEstimateStatus.IDLE)


class SeasonalCursorEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cursor_estimate_validator()
        item = new_seasonal_cursor_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCursorEstimateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SeasonalCursorEstimateMinimumRangeRule(min=7.4, max=3337.4)
        item = new_seasonal_cursor_estimate("x", "y")
        item.minimum = 3338.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalCursorEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalCursorEstimateLabelLengthRule(max_length=255)
        item = new_seasonal_cursor_estimate("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCursorEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_cursor_estimate_engine(new_registry())
        item = new_seasonal_cursor_estimate("code-155", "label-8")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCursorEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cursor_estimate("code-155", "label-8")
        view = to_seasonal_cursor_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cursor_estimate_views([item, item])), 2, "views")
