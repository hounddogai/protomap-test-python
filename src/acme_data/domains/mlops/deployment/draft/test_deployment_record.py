"""Tests of deployment record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.draft.deployment_record import (
    DeploymentRecordStatus,
    default_deployment_record_engine,
    new_deployment_record,
    new_memory_deployment_record_store,
)


class DeploymentRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_record("code-345", "name-607")
        self.assertEqual(item.status, DeploymentRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_deployment_record("code-345", "name-607")
        try:
            item.move_to(DeploymentRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_record("code-345", "name-607")
        item.status = DeploymentRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentRecordStatus.NEW)


class MemoryDeploymentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_record_store()
        item = new_deployment_record("code-345", "name-607")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_record_engine()
        item = new_deployment_record("code-345", "name-607")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
