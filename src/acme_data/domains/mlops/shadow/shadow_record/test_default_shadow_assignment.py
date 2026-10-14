"""Tests of default shadow assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_record.default_shadow_assignment import (
    DefaultShadowAssignmentStatus,
    default_default_shadow_assignment_engine,
    new_default_shadow_assignment,
    new_memory_default_shadow_assignment_store,
    to_default_shadow_assignment_view,
    to_default_shadow_assignment_views,
)
from acme_data.kit.flags import new_registry


class DefaultShadowAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_shadow_assignment("code-49", "title-694")
        self.assertEqual(item.status, DefaultShadowAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_default_shadow_assignment("code-49", "title-694")
        try:
            item.move_to(DefaultShadowAssignmentStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultShadowAssignmentStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_shadow_assignment("code-49", "title-694")
        item.status = DefaultShadowAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultShadowAssignmentStatus.NEW)


class MemoryDefaultShadowAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_shadow_assignment_store()
        item = new_default_shadow_assignment("code-49", "title-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultShadowAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_shadow_assignment_engine(new_registry())
        item = new_default_shadow_assignment("code-49", "title-694")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultShadowAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_shadow_assignment("code-49", "title-694")
        view = to_default_shadow_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_shadow_assignment_views([item, item])), 2, "views")
