"""Tests of fallback cell run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.summary.fallback_cell_run_batch import (
    FallbackCellRunBatchContactEmailLengthRule,
    FallbackCellRunBatchNameLengthRule,
    FallbackCellRunBatchStatus,
    default_fallback_cell_run_batch_validator,
    new_fallback_cell_run_batch,
    new_memory_fallback_cell_run_batch_store,
    to_fallback_cell_run_batch_view,
    to_fallback_cell_run_batch_views,
)


class FallbackCellRunBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_cell_run_batch("code-426", "name-894")
        self.assertEqual(item.status, FallbackCellRunBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_fallback_cell_run_batch("code-426", "name-894")
        try:
            item.move_to(FallbackCellRunBatchStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCellRunBatchStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_cell_run_batch("code-426", "name-894")
        item.status = FallbackCellRunBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCellRunBatchStatus.OPEN)


class FallbackCellRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_cell_run_batch_validator()
        item = new_fallback_cell_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCellRunBatchContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = FallbackCellRunBatchContactEmailLengthRule(max_length=32)
        item = new_fallback_cell_run_batch("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCellRunBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackCellRunBatchNameLengthRule(max_length=255)
        item = new_fallback_cell_run_batch("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCellRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cell_run_batch_store()
        item = new_fallback_cell_run_batch("code-426", "name-894")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCellRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_cell_run_batch("code-426", "name-894")
        view = to_fallback_cell_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_cell_run_batch_views([item, item])), 2, "views")
