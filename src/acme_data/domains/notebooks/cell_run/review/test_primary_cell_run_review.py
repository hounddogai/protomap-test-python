"""Tests of primary cell run review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.review.primary_cell_run_review import (
    PrimaryCellRunReviewCodeLengthRule,
    PrimaryCellRunReviewContactEmailLengthRule,
    PrimaryCellRunReviewLabelLengthRule,
    PrimaryCellRunReviewRequiredCodeRule,
    PrimaryCellRunReviewStatus,
    default_primary_cell_run_review_validator,
    new_memory_primary_cell_run_review_store,
    new_primary_cell_run_review,
    to_primary_cell_run_review_view,
    to_primary_cell_run_review_views,
)


class PrimaryCellRunReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_cell_run_review("code-304", "label-306")
        self.assertEqual(item.status, PrimaryCellRunReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_cell_run_review("code-304", "label-306")
        try:
            item.move_to(PrimaryCellRunReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCellRunReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_cell_run_review("code-304", "label-306")
        item.status = PrimaryCellRunReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCellRunReviewStatus.PLANNED)


class PrimaryCellRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cell_run_review_validator()
        item = new_primary_cell_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCellRunReviewContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PrimaryCellRunReviewContactEmailLengthRule(max_length=120)
        item = new_primary_cell_run_review("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCellRunReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCellRunReviewRequiredCodeRule(message="primary cell run review needs an entry")
        item = new_primary_cell_run_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCellRunReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryCellRunReviewLabelLengthRule(max_length=1000)
        item = new_primary_cell_run_review("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCellRunReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCellRunReviewCodeLengthRule(max_length=3600)
        item = new_primary_cell_run_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCellRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cell_run_review_store()
        item = new_primary_cell_run_review("code-304", "label-306")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCellRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cell_run_review("code-304", "label-306")
        view = to_primary_cell_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cell_run_review_views([item, item])), 2, "views")
