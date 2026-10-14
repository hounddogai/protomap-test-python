"""Tests of regional analysis target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.window.regional_analysis_target import (
    RegionalAnalysisTargetStatus,
    new_memory_regional_analysis_target_store,
    new_regional_analysis_target,
    to_regional_analysis_target_view,
    to_regional_analysis_target_views,
)


class RegionalAnalysisTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_analysis_target("code-924", "label-195")
        self.assertEqual(item.status, RegionalAnalysisTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_analysis_target("code-924", "label-195")
        try:
            item.move_to(RegionalAnalysisTargetStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAnalysisTargetStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_analysis_target("code-924", "label-195")
        item.status = RegionalAnalysisTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAnalysisTargetStatus.CREATED)


class MemoryRegionalAnalysisTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_analysis_target_store()
        item = new_regional_analysis_target("code-924", "label-195")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAnalysisTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_analysis_target("code-924", "label-195")
        view = to_regional_analysis_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_analysis_target_views([item, item])), 2, "views")
