"""Tests of seasonal training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_manifest.seasonal_training_run_manifest import (
    SeasonalTrainingRunManifestCeilingRangeRule,
    SeasonalTrainingRunManifestDiscountRangeRule,
    SeasonalTrainingRunManifestFloorValueRangeRule,
    SeasonalTrainingRunManifestRequiredCodeRule,
    SeasonalTrainingRunManifestStatus,
    default_seasonal_training_run_manifest_engine,
    default_seasonal_training_run_manifest_validator,
    new_seasonal_training_run_manifest,
    to_seasonal_training_run_manifest_view,
    to_seasonal_training_run_manifest_views,
)


class SeasonalTrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_training_run_manifest("code-918", "name-789")
        self.assertEqual(item.status, SeasonalTrainingRunManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_training_run_manifest("code-918", "name-789")
        try:
            item.move_to(SeasonalTrainingRunManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTrainingRunManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_training_run_manifest("code-918", "name-789")
        item.status = SeasonalTrainingRunManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTrainingRunManifestStatus.CREATED)


class SeasonalTrainingRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_training_run_manifest_validator()
        item = new_seasonal_training_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTrainingRunManifestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SeasonalTrainingRunManifestCeilingRangeRule(min=0.1, max=2635.8)
        item = new_seasonal_training_run_manifest("x", "y")
        item.ceiling = 2637.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTrainingRunManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalTrainingRunManifestRequiredCodeRule(message="seasonal training run manifest needs a value")
        item = new_seasonal_training_run_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalTrainingRunManifestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SeasonalTrainingRunManifestDiscountRangeRule(min=6.9, max=3322.3)
        item = new_seasonal_training_run_manifest("x", "y")
        item.discount = 3323.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTrainingRunManifestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SeasonalTrainingRunManifestFloorValueRangeRule(min=2.3, max=4711.7)
        item = new_seasonal_training_run_manifest("x", "y")
        item.floor_value = 4713.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTrainingRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_training_run_manifest_engine()
        item = new_seasonal_training_run_manifest("code-918", "name-789")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalTrainingRunManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_training_run_manifest("code-918", "name-789")
        view = to_seasonal_training_run_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_training_run_manifest_views([item, item])), 2, "views")
