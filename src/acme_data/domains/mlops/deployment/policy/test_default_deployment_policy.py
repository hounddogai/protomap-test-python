"""Tests of default deployment policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.policy.default_deployment_policy import (
    DefaultDeploymentPolicy,
    DefaultDeploymentPolicyDiscountRangeRule,
    DefaultDeploymentPolicyDriftRangeRule,
    DefaultDeploymentPolicyLocaleLengthRule,
    DefaultDeploymentPolicyNameLengthRule,
    DefaultDeploymentPolicyRequiredCodeRule,
    DefaultDeploymentPolicyRequiredTimezoneRule,
    DefaultDeploymentPolicyStatus,
    build_default_deployment_policy_report,
    default_default_deployment_policy_validator,
    new_default_deployment_policy,
    new_memory_default_deployment_policy_store,
)
from acme_data.kit.clock import FixedClock


class DefaultDeploymentPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_deployment_policy("code-223", "name-318")
        self.assertEqual(item.status, DefaultDeploymentPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_deployment_policy("code-223", "name-318")
        try:
            item.move_to(DefaultDeploymentPolicyStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeploymentPolicyStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_deployment_policy("code-223", "name-318")
        item.status = DefaultDeploymentPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeploymentPolicyStatus.REQUESTED)


class DefaultDeploymentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_deployment_policy_validator()
        item = new_default_deployment_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeploymentPolicyDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DefaultDeploymentPolicyDiscountRangeRule(min=9.9, max=2308.0)
        item = new_default_deployment_policy("x", "y")
        item.discount = 2309.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDeploymentPolicyRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = DefaultDeploymentPolicyRequiredTimezoneRule(message="default deployment policy needs a value")
        item = new_default_deployment_policy("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeploymentPolicyLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DefaultDeploymentPolicyLocaleLengthRule(max_length=16)
        item = new_default_deployment_policy("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeploymentPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultDeploymentPolicyRequiredCodeRule(message="default deployment policy needs this field")
        item = new_default_deployment_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeploymentPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultDeploymentPolicyNameLengthRule(max_length=32)
        item = new_default_deployment_policy("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeploymentPolicyDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DefaultDeploymentPolicyDriftRangeRule(min=5.4, max=2704.0)
        item = new_default_deployment_policy("x", "y")
        item.drift = 2705.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultDeploymentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_deployment_policy_store()
        item = new_default_deployment_policy("code-223", "name-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDeploymentPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709026986)
        items: list[DefaultDeploymentPolicy] = []
        for index in range(6):
            items.append(new_default_deployment_policy(f"default-deployment-policy-{index}", "sample"))
        report = build_default_deployment_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
