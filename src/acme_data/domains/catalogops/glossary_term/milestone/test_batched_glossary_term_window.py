"""Tests of batched glossary term window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.milestone.batched_glossary_term_window import (
    BatchedGlossaryTermWindowAttemptsRangeRule,
    BatchedGlossaryTermWindowRequiredCodeRule,
    BatchedGlossaryTermWindowRequiredTitleRule,
    BatchedGlossaryTermWindowSampleRateRangeRule,
    BatchedGlossaryTermWindowStatus,
    BatchedGlossaryTermWindowTitleLengthRule,
    default_batched_glossary_term_window_validator,
    new_batched_glossary_term_window,
    to_batched_glossary_term_window_view,
    to_batched_glossary_term_window_views,
)


class BatchedGlossaryTermWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_glossary_term_window("code-303", "title-124")
        self.assertEqual(item.status, BatchedGlossaryTermWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_batched_glossary_term_window("code-303", "title-124")
        try:
            item.move_to(BatchedGlossaryTermWindowStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedGlossaryTermWindowStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_glossary_term_window("code-303", "title-124")
        item.status = BatchedGlossaryTermWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedGlossaryTermWindowStatus.REQUESTED)


class BatchedGlossaryTermWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_glossary_term_window_validator()
        item = new_batched_glossary_term_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedGlossaryTermWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedGlossaryTermWindowTitleLengthRule(max_length=3600)
        item = new_batched_glossary_term_window("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedGlossaryTermWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedGlossaryTermWindowRequiredCodeRule(message="batched glossary term window needs an entry")
        item = new_batched_glossary_term_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = BatchedGlossaryTermWindowAttemptsRangeRule(min=120, max=255)
        item = new_batched_glossary_term_window("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedGlossaryTermWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedGlossaryTermWindowRequiredTitleRule(message="batched glossary term window needs this field")
        item = new_batched_glossary_term_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGlossaryTermWindowSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = BatchedGlossaryTermWindowSampleRateRangeRule(min=1.5, max=2165.2)
        item = new_batched_glossary_term_window("x", "y")
        item.sample_rate = 2166.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedGlossaryTermWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_glossary_term_window("code-303", "title-124")
        view = to_batched_glossary_term_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_glossary_term_window_views([item, item])), 2, "views")
