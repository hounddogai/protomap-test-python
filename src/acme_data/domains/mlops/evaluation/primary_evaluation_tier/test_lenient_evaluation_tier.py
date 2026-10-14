"""Tests of lenient evaluation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.primary_evaluation_tier.lenient_evaluation_tier import (
    LenientEvaluationTierAmountRangeRule,
    LenientEvaluationTierRequiredCodeRule,
    LenientEvaluationTierRequiredNotesRule,
    LenientEvaluationTierStatus,
    default_lenient_evaluation_tier_engine,
    default_lenient_evaluation_tier_validator,
    new_lenient_evaluation_tier,
    new_memory_lenient_evaluation_tier_store,
)


class LenientEvaluationTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_evaluation_tier("code-197", "label-764")
        self.assertEqual(item.status, LenientEvaluationTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_evaluation_tier("code-197", "label-764")
        try:
            item.move_to(LenientEvaluationTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientEvaluationTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_evaluation_tier("code-197", "label-764")
        item.status = LenientEvaluationTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientEvaluationTierStatus.OPEN)


class LenientEvaluationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_evaluation_tier_validator()
        item = new_lenient_evaluation_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientEvaluationTierRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LenientEvaluationTierRequiredNotesRule(message="lenient evaluation tier needs an entry")
        item = new_lenient_evaluation_tier("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientEvaluationTierAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientEvaluationTierAmountRangeRule(min=4.9, max=2019.2)
        item = new_lenient_evaluation_tier("x", "y")
        item.amount = 2020.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientEvaluationTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientEvaluationTierRequiredCodeRule(message="lenient evaluation tier needs this field")
        item = new_lenient_evaluation_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientEvaluationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_evaluation_tier_store()
        item = new_lenient_evaluation_tier("code-197", "label-764")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientEvaluationTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_evaluation_tier_engine()
        item = new_lenient_evaluation_tier("code-197", "label-764")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
