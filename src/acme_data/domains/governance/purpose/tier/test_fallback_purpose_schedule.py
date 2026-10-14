"""Tests of fallback purpose schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.tier.fallback_purpose_schedule import (
    FallbackPurposeScheduleStatus,
    default_fallback_purpose_schedule_engine,
    new_fallback_purpose_schedule,
    new_memory_fallback_purpose_schedule_store,
    to_fallback_purpose_schedule_view,
    to_fallback_purpose_schedule_views,
)
from acme_data.kit.flags import new_registry


class FallbackPurposeScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_purpose_schedule("code-499", "title-135")
        self.assertEqual(item.status, FallbackPurposeScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_purpose_schedule("code-499", "title-135")
        try:
            item.move_to(FallbackPurposeScheduleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackPurposeScheduleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_purpose_schedule("code-499", "title-135")
        item.status = FallbackPurposeScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackPurposeScheduleStatus.OPEN)


class MemoryFallbackPurposeScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_purpose_schedule_store()
        item = new_fallback_purpose_schedule("code-499", "title-135")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackPurposeScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_purpose_schedule_engine(new_registry())
        item = new_fallback_purpose_schedule("code-499", "title-135")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackPurposeScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_purpose_schedule("code-499", "title-135")
        view = to_fallback_purpose_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_purpose_schedule_views([item, item])), 2, "views")
