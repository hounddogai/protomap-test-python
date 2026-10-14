"""Tests of feature view target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.targets.feature_view_target import (
    FeatureViewTargetStatus,
    new_feature_view_target,
    new_memory_feature_view_target_store,
    to_feature_view_target_view,
    to_feature_view_target_views,
)


class FeatureViewTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_target("code-517", "title-883")
        self.assertEqual(item.status, FeatureViewTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_feature_view_target("code-517", "title-883")
        try:
            item.move_to(FeatureViewTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_target("code-517", "title-883")
        item.status = FeatureViewTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewTargetStatus.REQUESTED)


class MemoryFeatureViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_target_store()
        item = new_feature_view_target("code-517", "title-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_target("code-517", "title-883")
        view = to_feature_view_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_target_views([item, item])), 2, "views")
