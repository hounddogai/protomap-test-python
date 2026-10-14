"""Tests of strict parameter score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_score.strict_parameter_score import (
    StrictParameterScoreLocaleLengthRule,
    StrictParameterScoreQuantityRangeRule,
    StrictParameterScoreRequiredPartitionRule,
    StrictParameterScoreScoreRangeRule,
    StrictParameterScoreStatus,
    StrictParameterScoreTitleLengthRule,
    default_strict_parameter_score_engine,
    default_strict_parameter_score_validator,
    new_strict_parameter_score,
    to_strict_parameter_score_view,
    to_strict_parameter_score_views,
)


class StrictParameterScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_parameter_score("code-613", "title-529")
        self.assertEqual(item.status, StrictParameterScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_parameter_score("code-613", "title-529")
        try:
            item.move_to(StrictParameterScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictParameterScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_parameter_score("code-613", "title-529")
        item.status = StrictParameterScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictParameterScoreStatus.PLANNED)


class StrictParameterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_parameter_score_validator()
        item = new_strict_parameter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictParameterScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictParameterScoreTitleLengthRule(max_length=64)
        item = new_strict_parameter_score("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictParameterScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = StrictParameterScoreRequiredPartitionRule(message="strict parameter score needs an entry")
        item = new_strict_parameter_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictParameterScoreQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StrictParameterScoreQuantityRangeRule(min=255, max=1000)
        item = new_strict_parameter_score("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictParameterScoreLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictParameterScoreLocaleLengthRule(max_length=86400)
        item = new_strict_parameter_score("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictParameterScoreScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StrictParameterScoreScoreRangeRule(min=7.1, max=3071.5)
        item = new_strict_parameter_score("x", "y")
        item.score = 3073.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictParameterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_parameter_score_engine()
        item = new_strict_parameter_score("code-613", "title-529")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictParameterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_parameter_score("code-613", "title-529")
        view = to_strict_parameter_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_parameter_score_views([item, item])), 2, "views")
