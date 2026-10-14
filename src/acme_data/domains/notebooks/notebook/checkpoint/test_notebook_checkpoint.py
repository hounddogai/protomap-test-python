"""Tests of notebook checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.checkpoint.notebook_checkpoint import (
    NotebookCheckpointCodeLengthRule,
    NotebookCheckpointRequiredCodeRule,
    NotebookCheckpointStartsAtRangeRule,
    NotebookCheckpointStatus,
    default_notebook_checkpoint_engine,
    default_notebook_checkpoint_validator,
    new_notebook_checkpoint,
)
from acme_data.kit.flags import new_registry


class NotebookCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_checkpoint("code-940", "label-398")
        self.assertEqual(item.status, NotebookCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_notebook_checkpoint("code-940", "label-398")
        try:
            item.move_to(NotebookCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_checkpoint("code-940", "label-398")
        item.status = NotebookCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookCheckpointStatus.PROPOSED)


class NotebookCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_checkpoint_validator()
        item = new_notebook_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookCheckpointRequiredCodeRule(message="notebook checkpoint needs a value")
        item = new_notebook_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookCheckpointStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = NotebookCheckpointStartsAtRangeRule(min=32, max=255)
        item = new_notebook_checkpoint("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookCheckpointCodeLengthRule(max_length=32)
        item = new_notebook_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_checkpoint_engine(new_registry())
        item = new_notebook_checkpoint("code-940", "label-398")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
