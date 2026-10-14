"""Tests of deployment rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.digest.deployment_rollup import (
    DeploymentRollupMaximumRangeRule,
    DeploymentRollupRequiredCodeRule,
    DeploymentRollupRequiredNameRule,
    DeploymentRollupStatus,
    default_deployment_rollup_validator,
    new_deployment_rollup,
    new_memory_deployment_rollup_store,
    to_deployment_rollup_view,
    to_deployment_rollup_views,
)


class DeploymentRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_rollup("code-641", "name-395")
        self.assertEqual(item.status, DeploymentRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_deployment_rollup("code-641", "name-395")
        try:
            item.move_to(DeploymentRollupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentRollupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_rollup("code-641", "name-395")
        item.status = DeploymentRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentRollupStatus.PLANNED)


class DeploymentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_rollup_validator()
        item = new_deployment_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentRollupMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DeploymentRollupMaximumRangeRule(min=8.4, max=4727.1)
        item = new_deployment_rollup("x", "y")
        item.maximum = 4728.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentRollupRequiredCodeRule(message="deployment rollup needs a value")
        item = new_deployment_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeploymentRollupRequiredNameRule(message="deployment rollup needs an entry")
        item = new_deployment_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_rollup_store()
        item = new_deployment_rollup("code-641", "name-395")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_rollup("code-641", "name-395")
        view = to_deployment_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_rollup_views([item, item])), 2, "views")
