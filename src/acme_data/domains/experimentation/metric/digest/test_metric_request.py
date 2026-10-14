"""Tests of metric request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.digest.metric_request import (
    MetricRequestStatus,
    new_memory_metric_request_store,
    new_metric_request,
    to_metric_request_view,
    to_metric_request_views,
)


class MetricRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_metric_request("code-477", "name-26")
        self.assertEqual(item.status, MetricRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_metric_request("code-477", "name-26")
        try:
            item.move_to(MetricRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_metric_request("code-477", "name-26")
        item.status = MetricRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MetricRequestStatus.IDLE)


class MemoryMetricRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_request_store()
        item = new_metric_request("code-477", "name-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_request("code-477", "name-26")
        view = to_metric_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_request_views([item, item])), 2, "views")
