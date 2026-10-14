"""Tests of global exposure baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.snapshot.global_exposure_baseline import (
    GlobalExposureBaselineStatus,
    new_global_exposure_baseline,
    new_memory_global_exposure_baseline_store,
    to_global_exposure_baseline_view,
    to_global_exposure_baseline_views,
)


class GlobalExposureBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_exposure_baseline("code-551", "label-648")
        self.assertEqual(item.status, GlobalExposureBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_exposure_baseline("code-551", "label-648")
        try:
            item.move_to(GlobalExposureBaselineStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExposureBaselineStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_exposure_baseline("code-551", "label-648")
        item.status = GlobalExposureBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExposureBaselineStatus.PLANNED)


class MemoryGlobalExposureBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_exposure_baseline_store()
        item = new_global_exposure_baseline("code-551", "label-648")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExposureBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_exposure_baseline("code-551", "label-648")
        view = to_global_exposure_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_exposure_baseline_views([item, item])), 2, "views")
