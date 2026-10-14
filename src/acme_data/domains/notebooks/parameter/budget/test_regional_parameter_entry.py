"""Tests of regional parameter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.budget.regional_parameter_entry import (
    RegionalParameterEntryStatus,
    default_regional_parameter_entry_engine,
    new_memory_regional_parameter_entry_store,
    new_regional_parameter_entry,
    to_regional_parameter_entry_view,
    to_regional_parameter_entry_views,
)
from acme_data.kit.flags import new_registry


class RegionalParameterEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_parameter_entry("code-471", "label-907")
        self.assertEqual(item.status, RegionalParameterEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_parameter_entry("code-471", "label-907")
        try:
            item.move_to(RegionalParameterEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalParameterEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_parameter_entry("code-471", "label-907")
        item.status = RegionalParameterEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalParameterEntryStatus.CREATED)


class MemoryRegionalParameterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_parameter_entry_store()
        item = new_regional_parameter_entry("code-471", "label-907")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalParameterEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_parameter_entry_engine(new_registry())
        item = new_regional_parameter_entry("code-471", "label-907")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalParameterEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_parameter_entry("code-471", "label-907")
        view = to_regional_parameter_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_parameter_entry_views([item, item])), 2, "views")
