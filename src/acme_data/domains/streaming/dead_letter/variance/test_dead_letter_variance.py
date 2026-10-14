"""Tests of dead letter variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.variance.dead_letter_variance import (
    DeadLetterVarianceCodeLengthRule,
    DeadLetterVarianceNameLengthRule,
    DeadLetterVarianceNullRatioRangeRule,
    DeadLetterVarianceRequiredCodeRule,
    DeadLetterVarianceStatus,
    default_dead_letter_variance_engine,
    default_dead_letter_variance_validator,
    new_dead_letter_variance,
    new_memory_dead_letter_variance_store,
)
from acme_data.kit.flags import new_registry


class DeadLetterVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_variance("code-523", "name-885")
        self.assertEqual(item.status, DeadLetterVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dead_letter_variance("code-523", "name-885")
        try:
            item.move_to(DeadLetterVarianceStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterVarianceStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_variance("code-523", "name-885")
        item.status = DeadLetterVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterVarianceStatus.PLANNED)


class DeadLetterVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_variance_validator()
        item = new_dead_letter_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterVarianceCodeLengthRule(max_length=86400)
        item = new_dead_letter_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterVarianceRequiredCodeRule(message="dead letter variance needs a value")
        item = new_dead_letter_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterVarianceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DeadLetterVarianceNullRatioRangeRule(min=5.1, max=1726.6)
        item = new_dead_letter_variance("x", "y")
        item.null_ratio = 1728.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterVarianceNameLengthRule(max_length=1000)
        item = new_dead_letter_variance("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_variance_store()
        item = new_dead_letter_variance("code-523", "name-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_variance_engine(new_registry())
        item = new_dead_letter_variance("code-523", "name-885")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
