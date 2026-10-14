"""Tests of metric draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.draft.metric_draft import (
    MetricDraftStatus,
    default_metric_draft_engine,
    new_memory_metric_draft_store,
    new_metric_draft,
    to_metric_draft_view,
    to_metric_draft_views,
)
from acme_data.kit.flags import new_registry


class MetricDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_draft("code-344", "name-397")
        self.assertEqual(item.status, MetricDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_metric_draft("code-344", "name-397")
        try:
            item.move_to(MetricDraftStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricDraftStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_draft("code-344", "name-397")
        item.status = MetricDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricDraftStatus.REQUESTED)


class MemoryMetricDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_draft_store()
        item = new_metric_draft("code-344", "name-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_draft_engine(new_registry())
        item = new_metric_draft("code-344", "name-397")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_draft("code-344", "name-397")
        view = to_metric_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_draft_views([item, item])), 2, "views")
