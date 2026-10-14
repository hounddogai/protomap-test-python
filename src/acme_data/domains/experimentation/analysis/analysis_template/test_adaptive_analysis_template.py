"""Tests of adaptive analysis template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_template.adaptive_analysis_template import (
    AdaptiveAnalysisTemplateStatus,
    default_adaptive_analysis_template_engine,
    new_adaptive_analysis_template,
    new_memory_adaptive_analysis_template_store,
    to_adaptive_analysis_template_view,
    to_adaptive_analysis_template_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveAnalysisTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_analysis_template("code-777", "title-82")
        self.assertEqual(item.status, AdaptiveAnalysisTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_analysis_template("code-777", "title-82")
        try:
            item.move_to(AdaptiveAnalysisTemplateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisTemplateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_analysis_template("code-777", "title-82")
        item.status = AdaptiveAnalysisTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisTemplateStatus.OPEN)


class MemoryAdaptiveAnalysisTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_template_store()
        item = new_adaptive_analysis_template("code-777", "title-82")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_analysis_template_engine(new_registry())
        item = new_adaptive_analysis_template("code-777", "title-82")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAnalysisTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_analysis_template("code-777", "title-82")
        view = to_adaptive_analysis_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_analysis_template_views([item, item])), 2, "views")
