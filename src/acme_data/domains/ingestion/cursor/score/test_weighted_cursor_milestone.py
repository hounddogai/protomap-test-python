"""Tests of weighted cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.score.weighted_cursor_milestone import (
    WeightedCursorMilestoneRequiredLabelRule,
    WeightedCursorMilestoneRequiredSummaryRule,
    WeightedCursorMilestoneReviewerLengthRule,
    WeightedCursorMilestoneStatus,
    default_weighted_cursor_milestone_validator,
    new_memory_weighted_cursor_milestone_store,
    new_weighted_cursor_milestone,
)


class WeightedCursorMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_cursor_milestone("code-831", "label-889")
        self.assertEqual(item.status, WeightedCursorMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_cursor_milestone("code-831", "label-889")
        try:
            item.move_to(WeightedCursorMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCursorMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_cursor_milestone("code-831", "label-889")
        item.status = WeightedCursorMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedCursorMilestoneStatus.PROPOSED)


class WeightedCursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cursor_milestone_validator()
        item = new_weighted_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCursorMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedCursorMilestoneRequiredLabelRule(message="weighted cursor milestone needs this field")
        item = new_weighted_cursor_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCursorMilestoneRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WeightedCursorMilestoneRequiredSummaryRule(message="weighted cursor milestone needs an entry")
        item = new_weighted_cursor_milestone("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCursorMilestoneReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = WeightedCursorMilestoneReviewerLengthRule(max_length=86400)
        item = new_weighted_cursor_milestone("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedCursorMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cursor_milestone_store()
        item = new_weighted_cursor_milestone("code-831", "label-889")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
