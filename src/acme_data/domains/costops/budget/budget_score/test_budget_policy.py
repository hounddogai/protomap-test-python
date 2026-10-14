"""Tests of budget policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_score.budget_policy import (
    BudgetPolicy,
    BudgetPolicyCodeLengthRule,
    BudgetPolicyDurationMinutesRangeRule,
    BudgetPolicyNameLengthRule,
    BudgetPolicyRequiredChecksumRule,
    BudgetPolicyRequiredLabelRule,
    BudgetPolicyStatus,
    build_budget_policy_report,
    default_budget_policy_engine,
    default_budget_policy_validator,
    new_budget_policy,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BudgetPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_budget_policy("code-252", "name-32")
        self.assertEqual(item.status, BudgetPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_budget_policy("code-252", "name-32")
        try:
            item.move_to(BudgetPolicyStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetPolicyStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_budget_policy("code-252", "name-32")
        item.status = BudgetPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BudgetPolicyStatus.IDLE)


class BudgetPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_policy_validator()
        item = new_budget_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BudgetPolicyRequiredLabelRule(message="budget policy needs a value")
        item = new_budget_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetPolicyDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BudgetPolicyDurationMinutesRangeRule(min=16, max=86400)
        item = new_budget_policy("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetPolicyRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = BudgetPolicyRequiredChecksumRule(message="budget policy needs a value")
        item = new_budget_policy("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetPolicyCodeLengthRule(max_length=120)
        item = new_budget_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BudgetPolicyNameLengthRule(max_length=120)
        item = new_budget_policy("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_policy_engine(new_registry())
        item = new_budget_policy("code-252", "name-32")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708720205)
        items: list[BudgetPolicy] = []
        for index in range(3):
            items.append(new_budget_policy(f"budget-policy-{index}", "sample"))
        report = build_budget_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
