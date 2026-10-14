"""Tests of lenient classification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.review.lenient_classification_review import (
    LenientClassificationReviewStatus,
    new_lenient_classification_review,
    new_memory_lenient_classification_review_store,
    to_lenient_classification_review_view,
    to_lenient_classification_review_views,
)


class LenientClassificationReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_classification_review("code-909", "title-810")
        self.assertEqual(item.status, LenientClassificationReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_classification_review("code-909", "title-810")
        try:
            item.move_to(LenientClassificationReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientClassificationReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_classification_review("code-909", "title-810")
        item.status = LenientClassificationReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientClassificationReviewStatus.PLANNED)


class MemoryLenientClassificationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_classification_review_store()
        item = new_lenient_classification_review("code-909", "title-810")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientClassificationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_classification_review("code-909", "title-810")
        view = to_lenient_classification_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_classification_review_views([item, item])), 2, "views")
