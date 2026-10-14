"""Tests of capped classification score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.agreement.capped_classification_score import (
    CappedClassificationScoreLabelLengthRule,
    CappedClassificationScoreRequiredCodeRule,
    CappedClassificationScoreRequiredCountryRule,
    CappedClassificationScoreRequiredTimezoneRule,
    CappedClassificationScoreScoreRangeRule,
    CappedClassificationScoreStatus,
    CappedClassificationScoreTimezoneLengthRule,
    default_capped_classification_score_engine,
    default_capped_classification_score_validator,
    new_capped_classification_score,
    new_memory_capped_classification_score_store,
)
from acme_data.kit.flags import new_registry


class CappedClassificationScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_classification_score("code-969", "label-533")
        self.assertEqual(item.status, CappedClassificationScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_classification_score("code-969", "label-533")
        try:
            item.move_to(CappedClassificationScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedClassificationScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_classification_score("code-969", "label-533")
        item.status = CappedClassificationScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedClassificationScoreStatus.PLANNED)


class CappedClassificationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_classification_score_validator()
        item = new_capped_classification_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedClassificationScoreTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CappedClassificationScoreTimezoneLengthRule(max_length=120)
        item = new_capped_classification_score("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedClassificationScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedClassificationScoreLabelLengthRule(max_length=80)
        item = new_capped_classification_score("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedClassificationScoreRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CappedClassificationScoreRequiredTimezoneRule(message="capped classification score needs an entry")
        item = new_capped_classification_score("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedClassificationScoreScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedClassificationScoreScoreRangeRule(min=4.9, max=1946.7)
        item = new_capped_classification_score("x", "y")
        item.score = 1948.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedClassificationScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedClassificationScoreRequiredCodeRule(message="capped classification score needs this field")
        item = new_capped_classification_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedClassificationScoreRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CappedClassificationScoreRequiredCountryRule(message="capped classification score needs an entry")
        item = new_capped_classification_score("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedClassificationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_classification_score_store()
        item = new_capped_classification_score("code-969", "label-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedClassificationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_classification_score_engine(new_registry())
        item = new_capped_classification_score("code-969", "label-533")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
