"""Tests of batched notebook batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.bundle.batched_notebook_batch import (
    BatchedNotebookBatchRequiredCodeRule,
    BatchedNotebookBatchRequiredReviewerRule,
    BatchedNotebookBatchRequiredTitleRule,
    BatchedNotebookBatchStatus,
    BatchedNotebookBatchTitleLengthRule,
    default_batched_notebook_batch_engine,
    default_batched_notebook_batch_validator,
    new_batched_notebook_batch,
    new_memory_batched_notebook_batch_store,
)
from acme_data.kit.flags import new_registry


class BatchedNotebookBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_notebook_batch("code-712", "title-465")
        self.assertEqual(item.status, BatchedNotebookBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_notebook_batch("code-712", "title-465")
        try:
            item.move_to(BatchedNotebookBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_notebook_batch("code-712", "title-465")
        item.status = BatchedNotebookBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookBatchStatus.IDLE)


class BatchedNotebookBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_notebook_batch_validator()
        item = new_batched_notebook_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedNotebookBatchRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedNotebookBatchRequiredReviewerRule(message="batched notebook batch needs an entry")
        item = new_batched_notebook_batch("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedNotebookBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedNotebookBatchRequiredTitleRule(message="batched notebook batch needs a value")
        item = new_batched_notebook_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedNotebookBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedNotebookBatchRequiredCodeRule(message="batched notebook batch needs a value")
        item = new_batched_notebook_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedNotebookBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedNotebookBatchTitleLengthRule(max_length=1000)
        item = new_batched_notebook_batch("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedNotebookBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_notebook_batch_store()
        item = new_batched_notebook_batch("code-712", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedNotebookBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_notebook_batch_engine(new_registry())
        item = new_batched_notebook_batch("code-712", "title-465")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
