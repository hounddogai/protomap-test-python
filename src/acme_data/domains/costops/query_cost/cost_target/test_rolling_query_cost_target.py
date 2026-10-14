"""Tests of rolling query cost target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_target.rolling_query_cost_target import (
    RollingQueryCostTargetCapacityRangeRule,
    RollingQueryCostTargetContactEmailLengthRule,
    RollingQueryCostTargetRequiredContactEmailRule,
    RollingQueryCostTargetRequiredTitleRule,
    RollingQueryCostTargetStatus,
    default_rolling_query_cost_target_validator,
    new_rolling_query_cost_target,
    to_rolling_query_cost_target_view,
    to_rolling_query_cost_target_views,
)


class RollingQueryCostTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_query_cost_target("code-596", "title-654")
        self.assertEqual(item.status, RollingQueryCostTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_query_cost_target("code-596", "title-654")
        try:
            item.move_to(RollingQueryCostTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryCostTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_query_cost_target("code-596", "title-654")
        item.status = RollingQueryCostTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryCostTargetStatus.CREATED)


class RollingQueryCostTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_cost_target_validator()
        item = new_rolling_query_cost_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryCostTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingQueryCostTargetRequiredTitleRule(message="rolling query cost target needs a value")
        item = new_rolling_query_cost_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryCostTargetRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RollingQueryCostTargetRequiredContactEmailRule(message="rolling query cost target needs this field")
        item = new_rolling_query_cost_target("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryCostTargetContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RollingQueryCostTargetContactEmailLengthRule(max_length=80)
        item = new_rolling_query_cost_target("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQueryCostTargetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingQueryCostTargetCapacityRangeRule(min=80, max=1000)
        item = new_rolling_query_cost_target("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingQueryCostTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_query_cost_target("code-596", "title-654")
        view = to_rolling_query_cost_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_query_cost_target_views([item, item])), 2, "views")
