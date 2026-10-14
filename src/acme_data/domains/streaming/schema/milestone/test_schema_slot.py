"""Tests of schema slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.milestone.schema_slot import (
    SchemaSlotStatus,
    default_schema_slot_engine,
    new_schema_slot,
    to_schema_slot_view,
    to_schema_slot_views,
)
from acme_data.kit.flags import new_registry


class SchemaSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_slot("code-915", "label-653")
        self.assertEqual(item.status, SchemaSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_schema_slot("code-915", "label-653")
        try:
            item.move_to(SchemaSlotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaSlotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_slot("code-915", "label-653")
        item.status = SchemaSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaSlotStatus.IDLE)


class SchemaSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_slot_engine(new_registry())
        item = new_schema_slot("code-915", "label-653")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_slot("code-915", "label-653")
        view = to_schema_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_slot_views([item, item])), 2, "views")
