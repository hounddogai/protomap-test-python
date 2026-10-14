"""Tests of exposure cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.score.exposure_cycle import (
    ExposureCycleStatus,
    new_exposure_cycle,
    to_exposure_cycle_view,
    to_exposure_cycle_views,
)


class ExposureCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_exposure_cycle("code-967", "title-285")
        self.assertEqual(item.status, ExposureCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_exposure_cycle("code-967", "title-285")
        try:
            item.move_to(ExposureCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_exposure_cycle("code-967", "title-285")
        item.status = ExposureCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExposureCycleStatus.PROPOSED)


class ExposureCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_cycle("code-967", "title-285")
        view = to_exposure_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_cycle_views([item, item])), 2, "views")
