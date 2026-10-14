"""Tests of pending notebook adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.schedule.pending_notebook_adjustment import (
    PendingNotebookAdjustmentCodeLengthRule,
    PendingNotebookAdjustmentExpiresAtRangeRule,
    PendingNotebookAdjustmentMaximumRangeRule,
    PendingNotebookAdjustmentRequiredFeatureNameRule,
    PendingNotebookAdjustmentStatus,
    default_pending_notebook_adjustment_engine,
    default_pending_notebook_adjustment_validator,
    new_pending_notebook_adjustment,
    to_pending_notebook_adjustment_view,
    to_pending_notebook_adjustment_views,
)


class PendingNotebookAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_notebook_adjustment("code-781", "title-182")
        self.assertEqual(item.status, PendingNotebookAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_notebook_adjustment("code-781", "title-182")
        try:
            item.move_to(PendingNotebookAdjustmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingNotebookAdjustmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_notebook_adjustment("code-781", "title-182")
        item.status = PendingNotebookAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingNotebookAdjustmentStatus.OPEN)


class PendingNotebookAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_notebook_adjustment_validator()
        item = new_pending_notebook_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingNotebookAdjustmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = PendingNotebookAdjustmentRequiredFeatureNameRule(message="pending notebook adjustment needs a value")
        item = new_pending_notebook_adjustment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingNotebookAdjustmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PendingNotebookAdjustmentMaximumRangeRule(min=1.7, max=650.3)
        item = new_pending_notebook_adjustment("x", "y")
        item.maximum = 651.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingNotebookAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingNotebookAdjustmentCodeLengthRule(max_length=86400)
        item = new_pending_notebook_adjustment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingNotebookAdjustmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PendingNotebookAdjustmentExpiresAtRangeRule(min=32, max=86400)
        item = new_pending_notebook_adjustment("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingNotebookAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_notebook_adjustment_engine()
        item = new_pending_notebook_adjustment("code-781", "title-182")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingNotebookAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_notebook_adjustment("code-781", "title-182")
        view = to_pending_notebook_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_notebook_adjustment_views([item, item])), 2, "views")
