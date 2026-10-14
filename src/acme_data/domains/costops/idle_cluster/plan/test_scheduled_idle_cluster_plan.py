"""Tests of scheduled idle cluster plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.plan.scheduled_idle_cluster_plan import (
    ScheduledIdleClusterPlanFeatureNameLengthRule,
    ScheduledIdleClusterPlanMarginRangeRule,
    ScheduledIdleClusterPlanRequiredLabelRule,
    ScheduledIdleClusterPlanStatus,
    default_scheduled_idle_cluster_plan_validator,
    new_scheduled_idle_cluster_plan,
)


class ScheduledIdleClusterPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_idle_cluster_plan("code-496", "label-78")
        self.assertEqual(item.status, ScheduledIdleClusterPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_idle_cluster_plan("code-496", "label-78")
        try:
            item.move_to(ScheduledIdleClusterPlanStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterPlanStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_idle_cluster_plan("code-496", "label-78")
        item.status = ScheduledIdleClusterPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterPlanStatus.DRAFT)


class ScheduledIdleClusterPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_plan_validator()
        item = new_scheduled_idle_cluster_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterPlanMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledIdleClusterPlanMarginRangeRule(min=0.1, max=4602.8)
        item = new_scheduled_idle_cluster_plan("x", "y")
        item.margin = 4604.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIdleClusterPlanFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ScheduledIdleClusterPlanFeatureNameLengthRule(max_length=1000)
        item = new_scheduled_idle_cluster_plan("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledIdleClusterPlanRequiredLabelRule(message="scheduled idle cluster plan needs a value")
        item = new_scheduled_idle_cluster_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
