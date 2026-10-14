"""Tests of scheduled deployment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.record_item.scheduled_deployment_policy import (
    ScheduledDeploymentPolicyStatus,
    default_scheduled_deployment_policy_engine,
    new_memory_scheduled_deployment_policy_store,
    new_scheduled_deployment_policy,
    to_scheduled_deployment_policy_view,
    to_scheduled_deployment_policy_views,
)
from acme_data.kit.flags import new_registry


class ScheduledDeploymentPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_deployment_policy("code-239", "name-380")
        self.assertEqual(item.status, ScheduledDeploymentPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_deployment_policy("code-239", "name-380")
        try:
            item.move_to(ScheduledDeploymentPolicyStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentPolicyStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_deployment_policy("code-239", "name-380")
        item.status = ScheduledDeploymentPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentPolicyStatus.IDLE)


class MemoryScheduledDeploymentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_deployment_policy_store()
        item = new_scheduled_deployment_policy("code-239", "name-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledDeploymentPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_policy_engine(new_registry())
        item = new_scheduled_deployment_policy("code-239", "name-380")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDeploymentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_deployment_policy("code-239", "name-380")
        view = to_scheduled_deployment_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_deployment_policy_views([item, item])), 2, "views")
