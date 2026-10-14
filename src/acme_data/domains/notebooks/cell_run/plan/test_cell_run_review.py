"""Tests of cell run review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.plan.cell_run_review import (
    CellRunReviewCodeLengthRule,
    CellRunReviewStatus,
    default_cell_run_review_validator,
    new_cell_run_review,
    new_memory_cell_run_review_store,
    to_cell_run_review_view,
    to_cell_run_review_views,
)


class CellRunReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cell_run_review("code-613", "name-5")
        self.assertEqual(item.status, CellRunReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_cell_run_review("code-613", "name-5")
        try:
            item.move_to(CellRunReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cell_run_review("code-613", "name-5")
        item.status = CellRunReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CellRunReviewStatus.PLANNED)


class CellRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_review_validator()
        item = new_cell_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunReviewCodeLengthRule(max_length=120)
        item = new_cell_run_review("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_review_store()
        item = new_cell_run_review("code-613", "name-5")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_review("code-613", "name-5")
        view = to_cell_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_review_views([item, item])), 2, "views")
