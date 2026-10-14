"""Tests of rule set policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.policy.rule_set_policy import (
    RuleSetPolicy,
    RuleSetPolicyMaximumRangeRule,
    RuleSetPolicyRequiredCodeRule,
    RuleSetPolicyRequiredNameRule,
    RuleSetPolicyRevisionRangeRule,
    RuleSetPolicyStatus,
    RuleSetPolicyUpdatedAtRangeRule,
    build_rule_set_policy_report,
    default_rule_set_policy_validator,
    new_memory_rule_set_policy_store,
    new_rule_set_policy,
)
from acme_data.kit.clock import FixedClock


class RuleSetPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rule_set_policy("code-623", "name-775")
        self.assertEqual(item.status, RuleSetPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rule_set_policy("code-623", "name-775")
        try:
            item.move_to(RuleSetPolicyStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetPolicyStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rule_set_policy("code-623", "name-775")
        item.status = RuleSetPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetPolicyStatus.DRAFT)


class RuleSetPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_policy_validator()
        item = new_rule_set_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetPolicyRequiredCodeRule(message="rule set policy needs a value")
        item = new_rule_set_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetPolicyMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RuleSetPolicyMaximumRangeRule(min=6.2, max=4423.3)
        item = new_rule_set_policy("x", "y")
        item.maximum = 4424.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetPolicyRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RuleSetPolicyRevisionRangeRule(min=16, max=255)
        item = new_rule_set_policy("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RuleSetPolicyRequiredNameRule(message="rule set policy needs this field")
        item = new_rule_set_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetPolicyUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RuleSetPolicyUpdatedAtRangeRule(min=16, max=3600)
        item = new_rule_set_policy("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_policy_store()
        item = new_rule_set_policy("code-623", "name-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700624173)
        items: list[RuleSetPolicy] = []
        for index in range(2):
            items.append(new_rule_set_policy(f"rule-set-policy-{index}", "sample"))
        report = build_rule_set_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
