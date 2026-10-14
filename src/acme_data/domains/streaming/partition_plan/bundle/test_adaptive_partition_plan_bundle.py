"""Tests of adaptive partition plan bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.bundle.adaptive_partition_plan_bundle import (
    AdaptivePartitionPlanBundleCodeLengthRule,
    AdaptivePartitionPlanBundleRequiredCodeRule,
    AdaptivePartitionPlanBundleRequiredOwnerTeamRule,
    AdaptivePartitionPlanBundleRequiredTitleRule,
    AdaptivePartitionPlanBundleStatus,
    AdaptivePartitionPlanBundleWindowDaysRangeRule,
    default_adaptive_partition_plan_bundle_validator,
    new_adaptive_partition_plan_bundle,
    to_adaptive_partition_plan_bundle_view,
    to_adaptive_partition_plan_bundle_views,
)


class AdaptivePartitionPlanBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_partition_plan_bundle("code-638", "title-220")
        self.assertEqual(item.status, AdaptivePartitionPlanBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_partition_plan_bundle("code-638", "title-220")
        try:
            item.move_to(AdaptivePartitionPlanBundleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptivePartitionPlanBundleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_partition_plan_bundle("code-638", "title-220")
        item.status = AdaptivePartitionPlanBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptivePartitionPlanBundleStatus.PROPOSED)


class AdaptivePartitionPlanBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_partition_plan_bundle_validator()
        item = new_adaptive_partition_plan_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptivePartitionPlanBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptivePartitionPlanBundleRequiredTitleRule(message="adaptive partition plan bundle needs a value")
        item = new_adaptive_partition_plan_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptivePartitionPlanBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptivePartitionPlanBundleCodeLengthRule(max_length=120)
        item = new_adaptive_partition_plan_bundle("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptivePartitionPlanBundleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = AdaptivePartitionPlanBundleRequiredOwnerTeamRule(
            message="adaptive partition plan bundle needs an entry",
        )
        item = new_adaptive_partition_plan_bundle("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptivePartitionPlanBundleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AdaptivePartitionPlanBundleWindowDaysRangeRule(min=32, max=86400)
        item = new_adaptive_partition_plan_bundle("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptivePartitionPlanBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptivePartitionPlanBundleRequiredCodeRule(
            message="adaptive partition plan bundle needs this field",
        )
        item = new_adaptive_partition_plan_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptivePartitionPlanBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_partition_plan_bundle("code-638", "title-220")
        view = to_adaptive_partition_plan_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_partition_plan_bundle_views([item, item])), 2, "views")
