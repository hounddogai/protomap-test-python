"""Tests of pending deployment variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.request.pending_deployment_variance import (
    PendingDeploymentVarianceStatus,
    new_memory_pending_deployment_variance_store,
    new_pending_deployment_variance,
    to_pending_deployment_variance_view,
    to_pending_deployment_variance_views,
)


class PendingDeploymentVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_deployment_variance("code-392", "label-560")
        self.assertEqual(item.status, PendingDeploymentVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_deployment_variance("code-392", "label-560")
        try:
            item.move_to(PendingDeploymentVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeploymentVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_deployment_variance("code-392", "label-560")
        item.status = PendingDeploymentVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeploymentVarianceStatus.IDLE)


class MemoryPendingDeploymentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_deployment_variance_store()
        item = new_pending_deployment_variance("code-392", "label-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeploymentVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_deployment_variance("code-392", "label-560")
        view = to_pending_deployment_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_deployment_variance_views([item, item])), 2, "views")
