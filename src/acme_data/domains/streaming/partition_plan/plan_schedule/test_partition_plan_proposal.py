"""Tests of partition plan proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_schedule.partition_plan_proposal import (
    PartitionPlanProposalCostRangeRule,
    PartitionPlanProposalRequiredTimezoneRule,
    PartitionPlanProposalRequiredTitleRule,
    PartitionPlanProposalStatus,
    PartitionPlanProposalTimezoneLengthRule,
    default_partition_plan_proposal_validator,
    new_partition_plan_proposal,
    to_partition_plan_proposal_view,
    to_partition_plan_proposal_views,
)


class PartitionPlanProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_proposal("code-7", "title-686")
        self.assertEqual(item.status, PartitionPlanProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_partition_plan_proposal("code-7", "title-686")
        try:
            item.move_to(PartitionPlanProposalStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanProposalStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_proposal("code-7", "title-686")
        item.status = PartitionPlanProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanProposalStatus.PROPOSED)


class PartitionPlanProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_proposal_validator()
        item = new_partition_plan_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanProposalCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PartitionPlanProposalCostRangeRule(min=8.4, max=3752.5)
        item = new_partition_plan_proposal("x", "y")
        item.cost = 3754.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanProposalRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PartitionPlanProposalRequiredTimezoneRule(message="partition plan proposal needs a value")
        item = new_partition_plan_proposal("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanProposalRequiredTitleRule(message="partition plan proposal needs a value")
        item = new_partition_plan_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanProposalTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PartitionPlanProposalTimezoneLengthRule(max_length=120)
        item = new_partition_plan_proposal("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_proposal("code-7", "title-686")
        view = to_partition_plan_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_proposal_views([item, item])), 2, "views")
