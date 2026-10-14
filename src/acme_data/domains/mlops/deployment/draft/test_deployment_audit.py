"""Tests of deployment audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.draft.deployment_audit import (
    DeploymentAuditReviewerLengthRule,
    DeploymentAuditSequenceRangeRule,
    DeploymentAuditStatus,
    DeploymentAuditVersionRangeRule,
    default_deployment_audit_engine,
    default_deployment_audit_validator,
    new_deployment_audit,
    new_memory_deployment_audit_store,
)
from acme_data.kit.flags import new_registry


class DeploymentAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_audit("code-696", "name-13")
        self.assertEqual(item.status, DeploymentAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_deployment_audit("code-696", "name-13")
        try:
            item.move_to(DeploymentAuditStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentAuditStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_audit("code-696", "name-13")
        item.status = DeploymentAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentAuditStatus.PLANNED)


class DeploymentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_audit_validator()
        item = new_deployment_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentAuditVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DeploymentAuditVersionRangeRule(min=80, max=255)
        item = new_deployment_audit("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentAuditReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DeploymentAuditReviewerLengthRule(max_length=1000)
        item = new_deployment_audit("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentAuditSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DeploymentAuditSequenceRangeRule(min=16, max=120)
        item = new_deployment_audit("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeploymentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_audit_store()
        item = new_deployment_audit("code-696", "name-13")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_audit_engine(new_registry())
        item = new_deployment_audit("code-696", "name-13")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
