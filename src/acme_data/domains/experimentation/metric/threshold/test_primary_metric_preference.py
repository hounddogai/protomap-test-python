"""Tests of primary metric preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.threshold.primary_metric_preference import (
    PrimaryMetricPreferenceStatus,
    new_primary_metric_preference,
    to_primary_metric_preference_view,
    to_primary_metric_preference_views,
)


class PrimaryMetricPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_metric_preference("code-932", "name-902")
        self.assertEqual(item.status, PrimaryMetricPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_metric_preference("code-932", "name-902")
        try:
            item.move_to(PrimaryMetricPreferenceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMetricPreferenceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_metric_preference("code-932", "name-902")
        item.status = PrimaryMetricPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMetricPreferenceStatus.PROPOSED)


class PrimaryMetricPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_metric_preference("code-932", "name-902")
        view = to_primary_metric_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_metric_preference_views([item, item])), 2, "views")
