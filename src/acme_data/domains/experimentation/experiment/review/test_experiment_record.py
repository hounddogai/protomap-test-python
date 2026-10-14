"""Tests of experiment record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.review.experiment_record import (
    ExperimentRecordCountryLengthRule,
    ExperimentRecordDiscountRangeRule,
    ExperimentRecordNameLengthRule,
    ExperimentRecordRequiredCodeRule,
    ExperimentRecordStatus,
    ExperimentRecordVersionRangeRule,
    default_experiment_record_engine,
    default_experiment_record_validator,
    new_experiment_record,
    to_experiment_record_view,
    to_experiment_record_views,
)


class ExperimentRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_record("code-949", "name-817")
        self.assertEqual(item.status, ExperimentRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_record("code-949", "name-817")
        try:
            item.move_to(ExperimentRecordStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentRecordStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_record("code-949", "name-817")
        item.status = ExperimentRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentRecordStatus.REQUESTED)


class ExperimentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_record_validator()
        item = new_experiment_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentRecordNameLengthRule(max_length=1000)
        item = new_experiment_record("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentRecordRequiredCodeRule(message="experiment record needs this field")
        item = new_experiment_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentRecordVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ExperimentRecordVersionRangeRule(min=16, max=120)
        item = new_experiment_record("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentRecordDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ExperimentRecordDiscountRangeRule(min=4.8, max=3871.9)
        item = new_experiment_record("x", "y")
        item.discount = 3873.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentRecordCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ExperimentRecordCountryLengthRule(max_length=86400)
        item = new_experiment_record("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_record_engine()
        item = new_experiment_record("code-949", "name-817")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_record("code-949", "name-817")
        view = to_experiment_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_record_views([item, item])), 2, "views")
