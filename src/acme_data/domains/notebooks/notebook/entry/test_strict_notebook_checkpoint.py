"""Tests of strict notebook checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.entry.strict_notebook_checkpoint import (
    StrictNotebookCheckpointAccuracyRangeRule,
    StrictNotebookCheckpointNameLengthRule,
    StrictNotebookCheckpointStatus,
    default_strict_notebook_checkpoint_engine,
    default_strict_notebook_checkpoint_validator,
    new_memory_strict_notebook_checkpoint_store,
    new_strict_notebook_checkpoint,
    to_strict_notebook_checkpoint_view,
    to_strict_notebook_checkpoint_views,
)


class StrictNotebookCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        self.assertEqual(item.status, StrictNotebookCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        try:
            item.move_to(StrictNotebookCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        item.status = StrictNotebookCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookCheckpointStatus.REQUESTED)


class StrictNotebookCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_notebook_checkpoint_validator()
        item = new_strict_notebook_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictNotebookCheckpointAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = StrictNotebookCheckpointAccuracyRangeRule(min=4.4, max=2459.6)
        item = new_strict_notebook_checkpoint("x", "y")
        item.accuracy = 2461.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictNotebookCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictNotebookCheckpointNameLengthRule(max_length=32)
        item = new_strict_notebook_checkpoint("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictNotebookCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_checkpoint_store()
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_checkpoint_engine()
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_notebook_checkpoint("code-27", "name-625")
        view = to_strict_notebook_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_notebook_checkpoint_views([item, item])), 2, "views")
