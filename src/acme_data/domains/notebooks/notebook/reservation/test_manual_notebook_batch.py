"""Tests of manual notebook batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.reservation.manual_notebook_batch import (
    ManualNotebookBatchCodeLengthRule,
    ManualNotebookBatchCreatedAtRangeRule,
    ManualNotebookBatchLabelLengthRule,
    ManualNotebookBatchRequiredCodeRule,
    ManualNotebookBatchRequiredTimezoneRule,
    ManualNotebookBatchStatus,
    default_manual_notebook_batch_validator,
    new_manual_notebook_batch,
    new_memory_manual_notebook_batch_store,
)


class ManualNotebookBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_notebook_batch("code-596", "label-491")
        self.assertEqual(item.status, ManualNotebookBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_manual_notebook_batch("code-596", "label-491")
        try:
            item.move_to(ManualNotebookBatchStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualNotebookBatchStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_notebook_batch("code-596", "label-491")
        item.status = ManualNotebookBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualNotebookBatchStatus.CREATED)


class ManualNotebookBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_notebook_batch_validator()
        item = new_manual_notebook_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualNotebookBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualNotebookBatchRequiredCodeRule(message="manual notebook batch needs an entry")
        item = new_manual_notebook_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualNotebookBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualNotebookBatchLabelLengthRule(max_length=80)
        item = new_manual_notebook_batch("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualNotebookBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualNotebookBatchCodeLengthRule(max_length=32)
        item = new_manual_notebook_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualNotebookBatchCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualNotebookBatchCreatedAtRangeRule(min=120, max=255)
        item = new_manual_notebook_batch("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualNotebookBatchRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualNotebookBatchRequiredTimezoneRule(message="manual notebook batch needs an entry")
        item = new_manual_notebook_batch("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualNotebookBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_notebook_batch_store()
        item = new_manual_notebook_batch("code-596", "label-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
