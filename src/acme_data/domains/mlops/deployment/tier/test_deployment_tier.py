"""Tests of deployment tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.tier.deployment_tier import DeploymentTierStatus, new_deployment_tier


class DeploymentTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_tier("code-70", "name-347")
        self.assertEqual(item.status, DeploymentTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_deployment_tier("code-70", "name-347")
        try:
            item.move_to(DeploymentTierStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentTierStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_tier("code-70", "name-347")
        item.status = DeploymentTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentTierStatus.NEW)
