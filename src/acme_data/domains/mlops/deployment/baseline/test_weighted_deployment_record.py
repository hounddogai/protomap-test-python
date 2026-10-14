"""Tests of weighted deployment record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.baseline.weighted_deployment_record import (
    WeightedDeploymentRecordStatus,
    default_weighted_deployment_record_engine,
    new_memory_weighted_deployment_record_store,
    new_weighted_deployment_record,
)


class WeightedDeploymentRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_deployment_record("code-761", "title-529")
        self.assertEqual(item.status, WeightedDeploymentRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_deployment_record("code-761", "title-529")
        try:
            item.move_to(WeightedDeploymentRecordStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeploymentRecordStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_deployment_record("code-761", "title-529")
        item.status = WeightedDeploymentRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeploymentRecordStatus.IDLE)


class MemoryWeightedDeploymentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_deployment_record_store()
        item = new_weighted_deployment_record("code-761", "title-529")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeploymentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_deployment_record_engine()
        item = new_weighted_deployment_record("code-761", "title-529")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
