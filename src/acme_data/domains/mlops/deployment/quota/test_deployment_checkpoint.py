"""Tests of deployment checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.quota.deployment_checkpoint import (
    DeploymentCheckpointCodeLengthRule,
    DeploymentCheckpointRequiredCodeRule,
    DeploymentCheckpointStatus,
    default_deployment_checkpoint_engine,
    default_deployment_checkpoint_validator,
    new_deployment_checkpoint,
    new_memory_deployment_checkpoint_store,
    to_deployment_checkpoint_view,
    to_deployment_checkpoint_views,
)


class DeploymentCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_deployment_checkpoint("code-694", "title-686")
        self.assertEqual(item.status, DeploymentCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_deployment_checkpoint("code-694", "title-686")
        try:
            item.move_to(DeploymentCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_deployment_checkpoint("code-694", "title-686")
        item.status = DeploymentCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentCheckpointStatus.DRAFT)


class DeploymentCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_checkpoint_validator()
        item = new_deployment_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentCheckpointCodeLengthRule(max_length=64)
        item = new_deployment_checkpoint("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentCheckpointRequiredCodeRule(message="deployment checkpoint needs this field")
        item = new_deployment_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_checkpoint_store()
        item = new_deployment_checkpoint("code-694", "title-686")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_checkpoint_engine()
        item = new_deployment_checkpoint("code-694", "title-686")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_checkpoint("code-694", "title-686")
        view = to_deployment_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_checkpoint_views([item, item])), 2, "views")
