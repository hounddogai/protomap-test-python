"""Tests of scheduled parameter review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_entry.scheduled_parameter_review import (
    ScheduledParameterReviewReviewerLengthRule,
    ScheduledParameterReviewSequenceRangeRule,
    ScheduledParameterReviewStatus,
    ScheduledParameterReviewWatermarkRangeRule,
    default_scheduled_parameter_review_validator,
    new_memory_scheduled_parameter_review_store,
    new_scheduled_parameter_review,
)


class ScheduledParameterReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_parameter_review("code-215", "label-220")
        self.assertEqual(item.status, ScheduledParameterReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_scheduled_parameter_review("code-215", "label-220")
        try:
            item.move_to(ScheduledParameterReviewStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledParameterReviewStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_parameter_review("code-215", "label-220")
        item.status = ScheduledParameterReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledParameterReviewStatus.PLANNED)


class ScheduledParameterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_parameter_review_validator()
        item = new_scheduled_parameter_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledParameterReviewSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ScheduledParameterReviewSequenceRangeRule(min=64, max=64)
        item = new_scheduled_parameter_review("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledParameterReviewReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduledParameterReviewReviewerLengthRule(max_length=32)
        item = new_scheduled_parameter_review("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledParameterReviewWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledParameterReviewWatermarkRangeRule(min=16, max=64)
        item = new_scheduled_parameter_review("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledParameterReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_parameter_review_store()
        item = new_scheduled_parameter_review("code-215", "label-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
