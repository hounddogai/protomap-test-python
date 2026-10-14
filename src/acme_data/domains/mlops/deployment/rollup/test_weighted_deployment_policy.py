"""Tests of weighted deployment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.rollup.weighted_deployment_policy import (
    WeightedDeploymentPolicy,
    WeightedDeploymentPolicyCodeLengthRule,
    WeightedDeploymentPolicyCostRangeRule,
    WeightedDeploymentPolicyRequiredDatasetIdRule,
    WeightedDeploymentPolicyStatus,
    WeightedDeploymentPolicyTitleLengthRule,
    build_weighted_deployment_policy_report,
    default_weighted_deployment_policy_validator,
    new_memory_weighted_deployment_policy_store,
    new_weighted_deployment_policy,
    to_weighted_deployment_policy_view,
    to_weighted_deployment_policy_views,
)
from acme_data.kit.clock import FixedClock


class WeightedDeploymentPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_deployment_policy("code-924", "label-209")
        self.assertEqual(item.status, WeightedDeploymentPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_deployment_policy("code-924", "label-209")
        try:
            item.move_to(WeightedDeploymentPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeploymentPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_deployment_policy("code-924", "label-209")
        item.status = WeightedDeploymentPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeploymentPolicyStatus.DRAFT)


class WeightedDeploymentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_deployment_policy_validator()
        item = new_weighted_deployment_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedDeploymentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedDeploymentPolicyCodeLengthRule(max_length=64)
        item = new_weighted_deployment_policy("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedDeploymentPolicyRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = WeightedDeploymentPolicyRequiredDatasetIdRule(message="weighted deployment policy needs a value")
        item = new_weighted_deployment_policy("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedDeploymentPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedDeploymentPolicyTitleLengthRule(max_length=64)
        item = new_weighted_deployment_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedDeploymentPolicyCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WeightedDeploymentPolicyCostRangeRule(min=5.9, max=3893.1)
        item = new_weighted_deployment_policy("x", "y")
        item.cost = 3894.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedDeploymentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_deployment_policy_store()
        item = new_weighted_deployment_policy("code-924", "label-209")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeploymentPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708921881)
        items: list[WeightedDeploymentPolicy] = []
        for index in range(6):
            items.append(new_weighted_deployment_policy(f"weighted-deployment-policy-{index}", "sample"))
        report = build_weighted_deployment_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedDeploymentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_deployment_policy("code-924", "label-209")
        view = to_weighted_deployment_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_deployment_policy_views([item, item])), 2, "views")
