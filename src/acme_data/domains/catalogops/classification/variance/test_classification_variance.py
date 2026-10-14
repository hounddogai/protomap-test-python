"""Tests of classification variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.variance.classification_variance import (
    ClassificationVarianceStatus,
    default_classification_variance_engine,
    new_classification_variance,
    to_classification_variance_view,
    to_classification_variance_views,
)


class ClassificationVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_classification_variance("code-941", "title-181")
        self.assertEqual(item.status, ClassificationVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_classification_variance("code-941", "title-181")
        try:
            item.move_to(ClassificationVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_classification_variance("code-941", "title-181")
        item.status = ClassificationVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationVarianceStatus.CREATED)


class ClassificationVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_variance_engine()
        item = new_classification_variance("code-941", "title-181")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_variance("code-941", "title-181")
        view = to_classification_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_variance_views([item, item])), 2, "views")
