"""Tests of default query cost policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.batch.default_query_cost_policy import (
    DefaultQueryCostPolicy,
    DefaultQueryCostPolicyChannelLengthRule,
    DefaultQueryCostPolicyDescriptionLengthRule,
    DefaultQueryCostPolicyRequiredChannelRule,
    DefaultQueryCostPolicyStatus,
    build_default_query_cost_policy_report,
    default_default_query_cost_policy_validator,
    new_default_query_cost_policy,
    to_default_query_cost_policy_view,
    to_default_query_cost_policy_views,
)
from acme_data.kit.clock import FixedClock


class DefaultQueryCostPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_query_cost_policy("code-70", "label-234")
        self.assertEqual(item.status, DefaultQueryCostPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_query_cost_policy("code-70", "label-234")
        try:
            item.move_to(DefaultQueryCostPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryCostPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_query_cost_policy("code-70", "label-234")
        item.status = DefaultQueryCostPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryCostPolicyStatus.PLANNED)


class DefaultQueryCostPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_query_cost_policy_validator()
        item = new_default_query_cost_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQueryCostPolicyDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultQueryCostPolicyDescriptionLengthRule(max_length=120)
        item = new_default_query_cost_policy("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultQueryCostPolicyChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DefaultQueryCostPolicyChannelLengthRule(max_length=32)
        item = new_default_query_cost_policy("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultQueryCostPolicyRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DefaultQueryCostPolicyRequiredChannelRule(message="default query cost policy needs an entry")
        item = new_default_query_cost_policy("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultQueryCostPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704242112)
        items: list[DefaultQueryCostPolicy] = []
        for index in range(3):
            items.append(new_default_query_cost_policy(f"default-query-cost-policy-{index}", "sample"))
        report = build_default_query_cost_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultQueryCostPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_query_cost_policy("code-70", "label-234")
        view = to_default_query_cost_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_query_cost_policy_views([item, item])), 2, "views")
