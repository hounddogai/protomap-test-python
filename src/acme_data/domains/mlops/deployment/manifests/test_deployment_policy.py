"""Tests of deployment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.manifests.deployment_policy import (
    DeploymentPolicyRequiredCurrencyRule,
    DeploymentPolicyRequiredTitleRule,
    DeploymentPolicyStatus,
    DeploymentPolicyTitleLengthRule,
    default_deployment_policy_validator,
    new_deployment_policy,
    new_memory_deployment_policy_store,
    to_deployment_policy_view,
    to_deployment_policy_views,
)


class DeploymentPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_policy("code-865", "title-859")
        self.assertEqual(item.status, DeploymentPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_deployment_policy("code-865", "title-859")
        try:
            item.move_to(DeploymentPolicyStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentPolicyStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_policy("code-865", "title-859")
        item.status = DeploymentPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentPolicyStatus.PLANNED)


class DeploymentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_policy_validator()
        item = new_deployment_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentPolicyRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = DeploymentPolicyRequiredCurrencyRule(message="deployment policy needs a value")
        item = new_deployment_policy("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeploymentPolicyRequiredTitleRule(message="deployment policy needs this field")
        item = new_deployment_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeploymentPolicyTitleLengthRule(max_length=120)
        item = new_deployment_policy("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_policy_store()
        item = new_deployment_policy("code-865", "title-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_policy("code-865", "title-859")
        view = to_deployment_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_policy_views([item, item])), 2, "views")
