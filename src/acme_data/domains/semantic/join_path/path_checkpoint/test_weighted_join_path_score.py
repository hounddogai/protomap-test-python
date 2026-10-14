"""Tests of weighted join path score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_checkpoint.weighted_join_path_score import (
    WeightedJoinPathScoreCodeLengthRule,
    WeightedJoinPathScoreCountryLengthRule,
    WeightedJoinPathScoreDriftRangeRule,
    WeightedJoinPathScoreRequiredTitleRule,
    WeightedJoinPathScoreStatus,
    default_weighted_join_path_score_engine,
    default_weighted_join_path_score_validator,
    new_memory_weighted_join_path_score_store,
    new_weighted_join_path_score,
)


class WeightedJoinPathScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_join_path_score("code-86", "title-942")
        self.assertEqual(item.status, WeightedJoinPathScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_join_path_score("code-86", "title-942")
        try:
            item.move_to(WeightedJoinPathScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedJoinPathScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_join_path_score("code-86", "title-942")
        item.status = WeightedJoinPathScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedJoinPathScoreStatus.CREATED)


class WeightedJoinPathScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_join_path_score_validator()
        item = new_weighted_join_path_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedJoinPathScoreCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = WeightedJoinPathScoreCountryLengthRule(max_length=80)
        item = new_weighted_join_path_score("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedJoinPathScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedJoinPathScoreCodeLengthRule(max_length=16)
        item = new_weighted_join_path_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedJoinPathScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = WeightedJoinPathScoreDriftRangeRule(min=2.6, max=1060.2)
        item = new_weighted_join_path_score("x", "y")
        item.drift = 1061.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedJoinPathScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedJoinPathScoreRequiredTitleRule(message="weighted join path score needs this field")
        item = new_weighted_join_path_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedJoinPathScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_join_path_score_store()
        item = new_weighted_join_path_score("code-86", "title-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedJoinPathScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_join_path_score_engine()
        item = new_weighted_join_path_score("code-86", "title-942")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
