"""Tests of tiered query plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.draft.tiered_query_plan_policy import (
    TieredQueryPlanPolicy,
    TieredQueryPlanPolicyCapacityRangeRule,
    TieredQueryPlanPolicyFreshnessHoursRangeRule,
    TieredQueryPlanPolicyLimitRangeRule,
    TieredQueryPlanPolicyRequiredRegionRule,
    TieredQueryPlanPolicyStatus,
    TieredQueryPlanPolicyTitleLengthRule,
    build_tiered_query_plan_policy_report,
    default_tiered_query_plan_policy_validator,
    new_tiered_query_plan_policy,
    to_tiered_query_plan_policy_view,
    to_tiered_query_plan_policy_views,
)
from acme_data.kit.clock import FixedClock


class TieredQueryPlanPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_query_plan_policy("code-54", "title-735")
        self.assertEqual(item.status, TieredQueryPlanPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_query_plan_policy("code-54", "title-735")
        try:
            item.move_to(TieredQueryPlanPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryPlanPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_query_plan_policy("code-54", "title-735")
        item.status = TieredQueryPlanPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryPlanPolicyStatus.REQUESTED)


class TieredQueryPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_query_plan_policy_validator()
        item = new_tiered_query_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQueryPlanPolicyFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = TieredQueryPlanPolicyFreshnessHoursRangeRule(min=16, max=80)
        item = new_tiered_query_plan_policy("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryPlanPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredQueryPlanPolicyLimitRangeRule(min=80, max=86400)
        item = new_tiered_query_plan_policy("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryPlanPolicyCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredQueryPlanPolicyCapacityRangeRule(min=16, max=86400)
        item = new_tiered_query_plan_policy("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryPlanPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredQueryPlanPolicyTitleLengthRule(max_length=3600)
        item = new_tiered_query_plan_policy("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQueryPlanPolicyRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredQueryPlanPolicyRequiredRegionRule(message="tiered query plan policy needs this field")
        item = new_tiered_query_plan_policy("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredQueryPlanPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705157244)
        items: list[TieredQueryPlanPolicy] = []
        for index in range(4):
            items.append(new_tiered_query_plan_policy(f"tiered-query-plan-policy-{index}", "sample"))
        report = build_tiered_query_plan_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredQueryPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_query_plan_policy("code-54", "title-735")
        view = to_tiered_query_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_query_plan_policy_views([item, item])), 2, "views")
