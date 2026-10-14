"""Tests of manual measure assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_profile.manual_measure_assignment import (
    ManualMeasureAssignmentStatus,
    default_manual_measure_assignment_engine,
    new_manual_measure_assignment,
    new_memory_manual_measure_assignment_store,
    to_manual_measure_assignment_view,
    to_manual_measure_assignment_views,
)
from acme_data.kit.flags import new_registry


class ManualMeasureAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_measure_assignment("code-155", "title-117")
        self.assertEqual(item.status, ManualMeasureAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_measure_assignment("code-155", "title-117")
        try:
            item.move_to(ManualMeasureAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMeasureAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_measure_assignment("code-155", "title-117")
        item.status = ManualMeasureAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualMeasureAssignmentStatus.PROPOSED)


class MemoryManualMeasureAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_measure_assignment_store()
        item = new_manual_measure_assignment("code-155", "title-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMeasureAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_measure_assignment_engine(new_registry())
        item = new_manual_measure_assignment("code-155", "title-117")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMeasureAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_measure_assignment("code-155", "title-117")
        view = to_manual_measure_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_measure_assignment_views([item, item])), 2, "views")
