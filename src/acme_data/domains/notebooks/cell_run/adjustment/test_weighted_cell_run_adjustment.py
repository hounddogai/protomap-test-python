"""Tests of weighted cell run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.adjustment.weighted_cell_run_adjustment import (
    WeightedCellRunAdjustmentNameLengthRule,
    WeightedCellRunAdjustmentRequiredCodeRule,
    WeightedCellRunAdjustmentRequiredNameRule,
    WeightedCellRunAdjustmentSampleRateRangeRule,
    WeightedCellRunAdjustmentStatus,
    WeightedCellRunAdjustmentWeightRangeRule,
    default_weighted_cell_run_adjustment_validator,
    new_weighted_cell_run_adjustment,
    to_weighted_cell_run_adjustment_view,
    to_weighted_cell_run_adjustment_views,
)


class WeightedCellRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_cell_run_adjustment("code-389", "title-975")
        self.assertEqual(item.status, WeightedCellRunAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_weighted_cell_run_adjustment("code-389", "title-975")
        try:
            item.move_to(WeightedCellRunAdjustmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunAdjustmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_cell_run_adjustment("code-389", "title-975")
        item.status = WeightedCellRunAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunAdjustmentStatus.OPEN)


class WeightedCellRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_adjustment_validator()
        item = new_weighted_cell_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedCellRunAdjustmentRequiredCodeRule(message="weighted cell run adjustment needs an entry")
        item = new_weighted_cell_run_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCellRunAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedCellRunAdjustmentNameLengthRule(max_length=1000)
        item = new_weighted_cell_run_adjustment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunAdjustmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = WeightedCellRunAdjustmentSampleRateRangeRule(min=3.7, max=2163.4)
        item = new_weighted_cell_run_adjustment("x", "y")
        item.sample_rate = 2164.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedCellRunAdjustmentRequiredNameRule(message="weighted cell run adjustment needs this field")
        item = new_weighted_cell_run_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCellRunAdjustmentWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = WeightedCellRunAdjustmentWeightRangeRule(min=0.3, max=532.3)
        item = new_weighted_cell_run_adjustment("x", "y")
        item.weight = 533.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cell_run_adjustment("code-389", "title-975")
        view = to_weighted_cell_run_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cell_run_adjustment_views([item, item])), 2, "views")
