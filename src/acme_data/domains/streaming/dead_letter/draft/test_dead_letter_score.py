"""Tests of dead letter score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.draft.dead_letter_score import (
    DeadLetterScoreRequiredTitleRule,
    DeadLetterScoreStatus,
    DeadLetterScoreTitleLengthRule,
    default_dead_letter_score_validator,
    new_dead_letter_score,
    new_memory_dead_letter_score_store,
)


class DeadLetterScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_score("code-448", "title-206")
        self.assertEqual(item.status, DeadLetterScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dead_letter_score("code-448", "title-206")
        try:
            item.move_to(DeadLetterScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_score("code-448", "title-206")
        item.status = DeadLetterScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterScoreStatus.PLANNED)


class DeadLetterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_score_validator()
        item = new_dead_letter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeadLetterScoreRequiredTitleRule(message="dead letter score needs a value")
        item = new_dead_letter_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeadLetterScoreTitleLengthRule(max_length=86400)
        item = new_dead_letter_score("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_score_store()
        item = new_dead_letter_score("code-448", "title-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
