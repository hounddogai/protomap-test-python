"""Tests of seasonal exposure template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.seasonal_exposure_template.seasonal_exposure_template import (
    SeasonalExposureTemplateStatus,
    default_seasonal_exposure_template_engine,
    new_memory_seasonal_exposure_template_store,
    new_seasonal_exposure_template,
    to_seasonal_exposure_template_view,
    to_seasonal_exposure_template_views,
)
from acme_data.kit.flags import new_registry


class SeasonalExposureTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_exposure_template("code-169", "name-605")
        self.assertEqual(item.status, SeasonalExposureTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_seasonal_exposure_template("code-169", "name-605")
        try:
            item.move_to(SeasonalExposureTemplateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExposureTemplateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_exposure_template("code-169", "name-605")
        item.status = SeasonalExposureTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExposureTemplateStatus.NEW)


class MemorySeasonalExposureTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_exposure_template_store()
        item = new_seasonal_exposure_template("code-169", "name-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExposureTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_exposure_template_engine(new_registry())
        item = new_seasonal_exposure_template("code-169", "name-605")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExposureTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_exposure_template("code-169", "name-605")
        view = to_seasonal_exposure_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_exposure_template_views([item, item])), 2, "views")
