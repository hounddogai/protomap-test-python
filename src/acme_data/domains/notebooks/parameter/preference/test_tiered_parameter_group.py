"""Tests of tiered parameter group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.preference.tiered_parameter_group import (
    TieredParameterGroupStatus,
    default_tiered_parameter_group_engine,
    new_memory_tiered_parameter_group_store,
    new_tiered_parameter_group,
    to_tiered_parameter_group_view,
    to_tiered_parameter_group_views,
)
from acme_data.kit.flags import new_registry


class TieredParameterGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_parameter_group("code-325", "title-491")
        self.assertEqual(item.status, TieredParameterGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_parameter_group("code-325", "title-491")
        try:
            item.move_to(TieredParameterGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_parameter_group("code-325", "title-491")
        item.status = TieredParameterGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterGroupStatus.REQUESTED)


class MemoryTieredParameterGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_group_store()
        item = new_tiered_parameter_group("code-325", "title-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_parameter_group_engine(new_registry())
        item = new_tiered_parameter_group("code-325", "title-491")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredParameterGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_parameter_group("code-325", "title-491")
        view = to_tiered_parameter_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_parameter_group_views([item, item])), 2, "views")
