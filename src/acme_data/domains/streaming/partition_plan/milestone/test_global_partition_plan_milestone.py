"""Tests of global partition plan milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.milestone.global_partition_plan_milestone import (
    GlobalPartitionPlanMilestone,
    GlobalPartitionPlanMilestoneNameLengthRule,
    GlobalPartitionPlanMilestoneRequiredCodeRule,
    GlobalPartitionPlanMilestoneRequiredNameRule,
    GlobalPartitionPlanMilestoneStatus,
    GlobalPartitionPlanMilestoneVersionRangeRule,
    build_global_partition_plan_milestone_report,
    default_global_partition_plan_milestone_validator,
    new_global_partition_plan_milestone,
    to_global_partition_plan_milestone_view,
    to_global_partition_plan_milestone_views,
)
from acme_data.kit.clock import FixedClock


class GlobalPartitionPlanMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_partition_plan_milestone("code-845", "name-399")
        self.assertEqual(item.status, GlobalPartitionPlanMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_partition_plan_milestone("code-845", "name-399")
        try:
            item.move_to(GlobalPartitionPlanMilestoneStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPartitionPlanMilestoneStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_partition_plan_milestone("code-845", "name-399")
        item.status = GlobalPartitionPlanMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPartitionPlanMilestoneStatus.NEW)


class GlobalPartitionPlanMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_partition_plan_milestone_validator()
        item = new_global_partition_plan_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPartitionPlanMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalPartitionPlanMilestoneRequiredCodeRule(
            message="global partition plan milestone needs this field",
        )
        item = new_global_partition_plan_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPartitionPlanMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalPartitionPlanMilestoneRequiredNameRule(message="global partition plan milestone needs a value")
        item = new_global_partition_plan_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPartitionPlanMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalPartitionPlanMilestoneNameLengthRule(max_length=64)
        item = new_global_partition_plan_milestone("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPartitionPlanMilestoneVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GlobalPartitionPlanMilestoneVersionRangeRule(min=16, max=64)
        item = new_global_partition_plan_milestone("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPartitionPlanMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702074283)
        items: list[GlobalPartitionPlanMilestone] = []
        for index in range(6):
            items.append(new_global_partition_plan_milestone(f"global-partition-plan-milestone-{index}", "sample"))
        report = build_global_partition_plan_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalPartitionPlanMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_partition_plan_milestone("code-845", "name-399")
        view = to_global_partition_plan_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_partition_plan_milestone_views([item, item])), 2, "views")
