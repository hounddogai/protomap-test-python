"""Tests of capped deployment rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_schedule.capped_deployment_rule import (
    CappedDeploymentRuleStatus,
    default_capped_deployment_rule_engine,
    new_capped_deployment_rule,
    new_memory_capped_deployment_rule_store,
    to_capped_deployment_rule_view,
    to_capped_deployment_rule_views,
)
from acme_data.kit.flags import new_registry


class CappedDeploymentRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_deployment_rule("code-224", "title-357")
        self.assertEqual(item.status, CappedDeploymentRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_capped_deployment_rule("code-224", "title-357")
        try:
            item.move_to(CappedDeploymentRuleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeploymentRuleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_deployment_rule("code-224", "title-357")
        item.status = CappedDeploymentRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeploymentRuleStatus.REQUESTED)


class MemoryCappedDeploymentRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_deployment_rule_store()
        item = new_capped_deployment_rule("code-224", "title-357")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeploymentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_deployment_rule_engine(new_registry())
        item = new_capped_deployment_rule("code-224", "title-357")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDeploymentRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_deployment_rule("code-224", "title-357")
        view = to_capped_deployment_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_deployment_rule_views([item, item])), 2, "views")
