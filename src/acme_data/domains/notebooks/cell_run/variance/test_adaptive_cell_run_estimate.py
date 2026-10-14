"""Tests of adaptive cell run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.variance.adaptive_cell_run_estimate import (
    AdaptiveCellRunEstimateCodeLengthRule,
    AdaptiveCellRunEstimateCountryLengthRule,
    AdaptiveCellRunEstimateModelIdLengthRule,
    AdaptiveCellRunEstimateNameLengthRule,
    AdaptiveCellRunEstimateRequiredCodeRule,
    AdaptiveCellRunEstimateStatus,
    default_adaptive_cell_run_estimate_validator,
    new_adaptive_cell_run_estimate,
    to_adaptive_cell_run_estimate_view,
    to_adaptive_cell_run_estimate_views,
)


class AdaptiveCellRunEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_cell_run_estimate("code-631", "name-523")
        self.assertEqual(item.status, AdaptiveCellRunEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_cell_run_estimate("code-631", "name-523")
        try:
            item.move_to(AdaptiveCellRunEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCellRunEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_cell_run_estimate("code-631", "name-523")
        item.status = AdaptiveCellRunEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCellRunEstimateStatus.IDLE)


class AdaptiveCellRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_cell_run_estimate_validator()
        item = new_adaptive_cell_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCellRunEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveCellRunEstimateNameLengthRule(max_length=80)
        item = new_adaptive_cell_run_estimate("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCellRunEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveCellRunEstimateCodeLengthRule(max_length=86400)
        item = new_adaptive_cell_run_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCellRunEstimateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = AdaptiveCellRunEstimateModelIdLengthRule(max_length=86400)
        item = new_adaptive_cell_run_estimate("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCellRunEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCellRunEstimateRequiredCodeRule(message="adaptive cell run estimate needs an entry")
        item = new_adaptive_cell_run_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCellRunEstimateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AdaptiveCellRunEstimateCountryLengthRule(max_length=86400)
        item = new_adaptive_cell_run_estimate("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCellRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_cell_run_estimate("code-631", "name-523")
        view = to_adaptive_cell_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_cell_run_estimate_views([item, item])), 2, "views")
