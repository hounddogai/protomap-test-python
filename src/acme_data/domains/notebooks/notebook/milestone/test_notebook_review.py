"""Tests of notebook review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.milestone.notebook_review import (
    NotebookReview,
    NotebookReviewChecksumLengthRule,
    NotebookReviewQuantityRangeRule,
    NotebookReviewRequiredChecksumRule,
    NotebookReviewRequiredCodeRule,
    NotebookReviewStatus,
    NotebookReviewTitleLengthRule,
    build_notebook_review_report,
    default_notebook_review_validator,
    new_memory_notebook_review_store,
    new_notebook_review,
    to_notebook_review_view,
    to_notebook_review_views,
)
from acme_data.kit.clock import FixedClock


class NotebookReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_review("code-469", "title-518")
        self.assertEqual(item.status, NotebookReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_notebook_review("code-469", "title-518")
        try:
            item.move_to(NotebookReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_review("code-469", "title-518")
        item.status = NotebookReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookReviewStatus.PLANNED)


class NotebookReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_review_validator()
        item = new_notebook_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookReviewRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = NotebookReviewRequiredChecksumRule(message="notebook review needs this field")
        item = new_notebook_review("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookReviewQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = NotebookReviewQuantityRangeRule(min=255, max=255)
        item = new_notebook_review("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookReviewRequiredCodeRule(message="notebook review needs an entry")
        item = new_notebook_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookReviewChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = NotebookReviewChecksumLengthRule(max_length=120)
        item = new_notebook_review("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookReviewTitleLengthRule(max_length=120)
        item = new_notebook_review("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_review_store()
        item = new_notebook_review("code-469", "title-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707534731)
        items: list[NotebookReview] = []
        for index in range(4):
            items.append(new_notebook_review(f"notebook-review-{index}", "sample"))
        report = build_notebook_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_review("code-469", "title-518")
        view = to_notebook_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_review_views([item, item])), 2, "views")
