"""Tests of weighted deployment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.notice.weighted_deployment_notice import (
    WeightedDeploymentNoticeStatus,
    new_memory_weighted_deployment_notice_store,
    new_weighted_deployment_notice,
    to_weighted_deployment_notice_view,
    to_weighted_deployment_notice_views,
)


class WeightedDeploymentNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_deployment_notice("code-149", "name-674")
        self.assertEqual(item.status, WeightedDeploymentNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_deployment_notice("code-149", "name-674")
        try:
            item.move_to(WeightedDeploymentNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeploymentNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_deployment_notice("code-149", "name-674")
        item.status = WeightedDeploymentNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeploymentNoticeStatus.NEW)


class MemoryWeightedDeploymentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_deployment_notice_store()
        item = new_weighted_deployment_notice("code-149", "name-674")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeploymentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_deployment_notice("code-149", "name-674")
        view = to_weighted_deployment_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_deployment_notice_views([item, item])), 2, "views")
