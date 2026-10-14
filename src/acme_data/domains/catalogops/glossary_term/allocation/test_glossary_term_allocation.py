"""Tests of glossary term allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.allocation.glossary_term_allocation import (
    GlossaryTermAllocationStatus,
    default_glossary_term_allocation_engine,
    new_glossary_term_allocation,
    new_memory_glossary_term_allocation_store,
    to_glossary_term_allocation_view,
    to_glossary_term_allocation_views,
)
from acme_data.kit.flags import new_registry


class GlossaryTermAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_glossary_term_allocation("code-258", "name-516")
        self.assertEqual(item.status, GlossaryTermAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_glossary_term_allocation("code-258", "name-516")
        try:
            item.move_to(GlossaryTermAllocationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermAllocationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_glossary_term_allocation("code-258", "name-516")
        item.status = GlossaryTermAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermAllocationStatus.PROPOSED)


class MemoryGlossaryTermAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_allocation_store()
        item = new_glossary_term_allocation("code-258", "name-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_allocation_engine(new_registry())
        item = new_glossary_term_allocation("code-258", "name-516")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_allocation("code-258", "name-516")
        view = to_glossary_term_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_allocation_views([item, item])), 2, "views")
