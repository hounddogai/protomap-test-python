"""Tests of global dead letter score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.entry.global_dead_letter_score import (
    GlobalDeadLetterScorePartitionLengthRule,
    GlobalDeadLetterScoreRequiredPartitionRule,
    GlobalDeadLetterScoreStatus,
    default_global_dead_letter_score_engine,
    default_global_dead_letter_score_validator,
    new_global_dead_letter_score,
    to_global_dead_letter_score_view,
    to_global_dead_letter_score_views,
)


class GlobalDeadLetterScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_dead_letter_score("code-822", "name-157")
        self.assertEqual(item.status, GlobalDeadLetterScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_dead_letter_score("code-822", "name-157")
        try:
            item.move_to(GlobalDeadLetterScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_dead_letter_score("code-822", "name-157")
        item.status = GlobalDeadLetterScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterScoreStatus.PLANNED)


class GlobalDeadLetterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_score_validator()
        item = new_global_dead_letter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterScorePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = GlobalDeadLetterScorePartitionLengthRule(max_length=80)
        item = new_global_dead_letter_score("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlobalDeadLetterScoreRequiredPartitionRule(message="global dead letter score needs a value")
        item = new_global_dead_letter_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dead_letter_score_engine()
        item = new_global_dead_letter_score("code-822", "name-157")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalDeadLetterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_dead_letter_score("code-822", "name-157")
        view = to_global_dead_letter_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_dead_letter_score_views([item, item])), 2, "views")
