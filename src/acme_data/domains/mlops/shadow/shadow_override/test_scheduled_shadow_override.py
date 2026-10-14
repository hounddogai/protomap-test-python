"""Tests of scheduled shadow override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_override.scheduled_shadow_override import (
    ScheduledShadowOverrideStatus,
    new_memory_scheduled_shadow_override_store,
    new_scheduled_shadow_override,
    to_scheduled_shadow_override_view,
    to_scheduled_shadow_override_views,
)


class ScheduledShadowOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_shadow_override("code-652", "title-881")
        self.assertEqual(item.status, ScheduledShadowOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_shadow_override("code-652", "title-881")
        try:
            item.move_to(ScheduledShadowOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledShadowOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_shadow_override("code-652", "title-881")
        item.status = ScheduledShadowOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledShadowOverrideStatus.PLANNED)


class MemoryScheduledShadowOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_shadow_override_store()
        item = new_scheduled_shadow_override("code-652", "title-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledShadowOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_shadow_override("code-652", "title-881")
        view = to_scheduled_shadow_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_shadow_override_views([item, item])), 2, "views")
