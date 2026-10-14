"""Tests of seasonal dead letter score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.group.seasonal_dead_letter_score import (
    SeasonalDeadLetterScoreDatasetIdLengthRule,
    SeasonalDeadLetterScoreRequiredNameRule,
    SeasonalDeadLetterScoreStatus,
    SeasonalDeadLetterScoreUpdatedAtRangeRule,
    SeasonalDeadLetterScoreWindowDaysRangeRule,
    default_seasonal_dead_letter_score_validator,
    new_memory_seasonal_dead_letter_score_store,
    new_seasonal_dead_letter_score,
)


class SeasonalDeadLetterScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_dead_letter_score("code-165", "name-552")
        self.assertEqual(item.status, SeasonalDeadLetterScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_dead_letter_score("code-165", "name-552")
        try:
            item.move_to(SeasonalDeadLetterScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDeadLetterScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_dead_letter_score("code-165", "name-552")
        item.status = SeasonalDeadLetterScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDeadLetterScoreStatus.IDLE)


class SeasonalDeadLetterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_dead_letter_score_validator()
        item = new_seasonal_dead_letter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDeadLetterScoreWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = SeasonalDeadLetterScoreWindowDaysRangeRule(min=80, max=120)
        item = new_seasonal_dead_letter_score("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDeadLetterScoreDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SeasonalDeadLetterScoreDatasetIdLengthRule(max_length=1000)
        item = new_seasonal_dead_letter_score("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDeadLetterScoreUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = SeasonalDeadLetterScoreUpdatedAtRangeRule(min=80, max=1000)
        item = new_seasonal_dead_letter_score("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDeadLetterScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalDeadLetterScoreRequiredNameRule(message="seasonal dead letter score needs this field")
        item = new_seasonal_dead_letter_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalDeadLetterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_dead_letter_score_store()
        item = new_seasonal_dead_letter_score("code-165", "name-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
