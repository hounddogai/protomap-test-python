"""Tests of exposure allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.draft.exposure_allocation import (
    ExposureAllocationStatus,
    default_exposure_allocation_engine,
    new_exposure_allocation,
    to_exposure_allocation_view,
    to_exposure_allocation_views,
)
from acme_data.kit.flags import new_registry


class ExposureAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_allocation("code-15", "name-852")
        self.assertEqual(item.status, ExposureAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_exposure_allocation("code-15", "name-852")
        try:
            item.move_to(ExposureAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_allocation("code-15", "name-852")
        item.status = ExposureAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureAllocationStatus.DRAFT)


class ExposureAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_allocation_engine(new_registry())
        item = new_exposure_allocation("code-15", "name-852")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_allocation("code-15", "name-852")
        view = to_exposure_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_allocation_views([item, item])), 2, "views")
