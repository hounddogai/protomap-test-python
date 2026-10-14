"""Tests of deployment group."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.group.deployment_group import (
    DeploymentGroupStatus,
    default_deployment_group_engine,
    new_deployment_group,
    new_memory_deployment_group_store,
)
from acme_data.kit.flags import new_registry


class DeploymentGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_group("code-544", "title-210")
        self.assertEqual(item.status, DeploymentGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_deployment_group("code-544", "title-210")
        try:
            item.move_to(DeploymentGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_group("code-544", "title-210")
        item.status = DeploymentGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentGroupStatus.NEW)


class MemoryDeploymentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_group_store()
        item = new_deployment_group("code-544", "title-210")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_group_engine(new_registry())
        item = new_deployment_group("code-544", "title-210")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
