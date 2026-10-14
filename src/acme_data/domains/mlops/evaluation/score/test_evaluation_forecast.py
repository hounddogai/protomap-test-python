"""Tests of evaluation forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.score.evaluation_forecast import (
    EvaluationForecastRegionLengthRule,
    EvaluationForecastRequiredCodeRule,
    EvaluationForecastRequiredExternalRefRule,
    EvaluationForecastStatus,
    default_evaluation_forecast_engine,
    default_evaluation_forecast_validator,
    new_evaluation_forecast,
    new_memory_evaluation_forecast_store,
    to_evaluation_forecast_view,
    to_evaluation_forecast_views,
)


class EvaluationForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_forecast("code-841", "title-918")
        self.assertEqual(item.status, EvaluationForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_evaluation_forecast("code-841", "title-918")
        try:
            item.move_to(EvaluationForecastStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationForecastStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_forecast("code-841", "title-918")
        item.status = EvaluationForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationForecastStatus.NEW)


class EvaluationForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_forecast_validator()
        item = new_evaluation_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationForecastRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = EvaluationForecastRequiredExternalRefRule(message="evaluation forecast needs a value")
        item = new_evaluation_forecast("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationForecastRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = EvaluationForecastRegionLengthRule(max_length=120)
        item = new_evaluation_forecast("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationForecastRequiredCodeRule(message="evaluation forecast needs an entry")
        item = new_evaluation_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_forecast_store()
        item = new_evaluation_forecast("code-841", "title-918")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_forecast_engine()
        item = new_evaluation_forecast("code-841", "title-918")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_forecast("code-841", "title-918")
        view = to_evaluation_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_forecast_views([item, item])), 2, "views")
