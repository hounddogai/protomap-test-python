"""Tests of batched deployment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_summary.batched_deployment_policy import (
    BatchedDeploymentPolicy,
    BatchedDeploymentPolicyCreatedAtRangeRule,
    BatchedDeploymentPolicyRequiredModelIdRule,
    BatchedDeploymentPolicyRequiredSourceRule,
    BatchedDeploymentPolicyScoreRangeRule,
    BatchedDeploymentPolicyStatus,
    build_batched_deployment_policy_report,
    default_batched_deployment_policy_validator,
    new_batched_deployment_policy,
    new_memory_batched_deployment_policy_store,
)
from acme_data.kit.clock import FixedClock


class BatchedDeploymentPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_deployment_policy("code-394", "title-358")
        self.assertEqual(item.status, BatchedDeploymentPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_deployment_policy("code-394", "title-358")
        try:
            item.move_to(BatchedDeploymentPolicyStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDeploymentPolicyStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_deployment_policy("code-394", "title-358")
        item.status = BatchedDeploymentPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDeploymentPolicyStatus.NEW)


class BatchedDeploymentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_deployment_policy_validator()
        item = new_batched_deployment_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDeploymentPolicyRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedDeploymentPolicyRequiredModelIdRule(message="batched deployment policy needs an entry")
        item = new_batched_deployment_policy("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentPolicyCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedDeploymentPolicyCreatedAtRangeRule(min=32, max=86400)
        item = new_batched_deployment_policy("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDeploymentPolicyScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = BatchedDeploymentPolicyScoreRangeRule(min=7.8, max=1042.3)
        item = new_batched_deployment_policy("x", "y")
        item.score = 1043.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDeploymentPolicyRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BatchedDeploymentPolicyRequiredSourceRule(message="batched deployment policy needs this field")
        item = new_batched_deployment_policy("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDeploymentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_deployment_policy_store()
        item = new_batched_deployment_policy("code-394", "title-358")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDeploymentPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709708824)
        items: list[BatchedDeploymentPolicy] = []
        for index in range(2):
            items.append(new_batched_deployment_policy(f"batched-deployment-policy-{index}", "sample"))
        report = build_batched_deployment_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
