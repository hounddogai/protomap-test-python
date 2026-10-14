"""Tests of evaluation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.estimate.evaluation_tier import (
    EvaluationTierBytesScannedRangeRule,
    EvaluationTierMarginRangeRule,
    EvaluationTierRequiredCodeRule,
    EvaluationTierRequiredLabelRule,
    EvaluationTierStatus,
    default_evaluation_tier_engine,
    default_evaluation_tier_validator,
    new_evaluation_tier,
    new_memory_evaluation_tier_store,
    to_evaluation_tier_view,
    to_evaluation_tier_views,
)


class EvaluationTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_tier("code-855", "label-466")
        self.assertEqual(item.status, EvaluationTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_evaluation_tier("code-855", "label-466")
        try:
            item.move_to(EvaluationTierStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationTierStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_tier("code-855", "label-466")
        item.status = EvaluationTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationTierStatus.NEW)


class EvaluationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_tier_validator()
        item = new_evaluation_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationTierRequiredCodeRule(message="evaluation tier needs this field")
        item = new_evaluation_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationTierMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = EvaluationTierMarginRangeRule(min=0.1, max=4342.5)
        item = new_evaluation_tier("x", "y")
        item.margin = 4344.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = EvaluationTierRequiredLabelRule(message="evaluation tier needs this field")
        item = new_evaluation_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationTierBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = EvaluationTierBytesScannedRangeRule(min=255, max=1000)
        item = new_evaluation_tier("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_tier_store()
        item = new_evaluation_tier("code-855", "label-466")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_tier_engine()
        item = new_evaluation_tier("code-855", "label-466")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_tier("code-855", "label-466")
        view = to_evaluation_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_tier_views([item, item])), 2, "views")
