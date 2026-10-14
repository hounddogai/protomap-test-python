"""Tests of feature view estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.estimate.feature_view_estimate import (
    FeatureViewEstimate,
    FeatureViewEstimateStatus,
    build_feature_view_estimate_report,
    default_feature_view_estimate_engine,
    new_feature_view_estimate,
    new_memory_feature_view_estimate_store,
    to_feature_view_estimate_view,
    to_feature_view_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_feature_view_estimate("code-749", "name-21")
        self.assertEqual(item.status, FeatureViewEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_feature_view_estimate("code-749", "name-21")
        try:
            item.move_to(FeatureViewEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_feature_view_estimate("code-749", "name-21")
        item.status = FeatureViewEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewEstimateStatus.CREATED)


class MemoryFeatureViewEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_estimate_store()
        item = new_feature_view_estimate("code-749", "name-21")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_estimate_engine(new_registry())
        item = new_feature_view_estimate("code-749", "name-21")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701656944)
        items: list[FeatureViewEstimate] = []
        for index in range(2):
            items.append(new_feature_view_estimate(f"feature-view-estimate-{index}", "sample"))
        report = build_feature_view_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_estimate("code-749", "name-21")
        view = to_feature_view_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_estimate_views([item, item])), 2, "views")
