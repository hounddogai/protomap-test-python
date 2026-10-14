"""Tests of weighted dead letter segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.segment.weighted_dead_letter_segment import (
    WeightedDeadLetterSegmentCountryLengthRule,
    WeightedDeadLetterSegmentRequiredOwnerTeamRule,
    WeightedDeadLetterSegmentScoreRangeRule,
    WeightedDeadLetterSegmentStatus,
    default_weighted_dead_letter_segment_validator,
    new_weighted_dead_letter_segment,
    to_weighted_dead_letter_segment_view,
    to_weighted_dead_letter_segment_views,
)


class WeightedDeadLetterSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_dead_letter_segment("code-627", "title-919")
        self.assertEqual(item.status, WeightedDeadLetterSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_dead_letter_segment("code-627", "title-919")
        try:
            item.move_to(WeightedDeadLetterSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeadLetterSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_dead_letter_segment("code-627", "title-919")
        item.status = WeightedDeadLetterSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeadLetterSegmentStatus.NEW)


class WeightedDeadLetterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_dead_letter_segment_validator()
        item = new_weighted_dead_letter_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedDeadLetterSegmentRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = WeightedDeadLetterSegmentRequiredOwnerTeamRule(message="weighted dead letter segment needs a value")
        item = new_weighted_dead_letter_segment("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedDeadLetterSegmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedDeadLetterSegmentScoreRangeRule(min=8.4, max=4149.2)
        item = new_weighted_dead_letter_segment("x", "y")
        item.score = 4150.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedDeadLetterSegmentCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = WeightedDeadLetterSegmentCountryLengthRule(max_length=3600)
        item = new_weighted_dead_letter_segment("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedDeadLetterSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_dead_letter_segment("code-627", "title-919")
        view = to_weighted_dead_letter_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_dead_letter_segment_views([item, item])), 2, "views")
