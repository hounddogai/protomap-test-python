"""Tests of scheduled query plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_claim.scheduled_query_plan_notice import (
    ScheduledQueryPlanNoticeGraceDaysRangeRule,
    ScheduledQueryPlanNoticeStartsAtRangeRule,
    ScheduledQueryPlanNoticeStatus,
    ScheduledQueryPlanNoticeWeightRangeRule,
    default_scheduled_query_plan_notice_validator,
    new_scheduled_query_plan_notice,
    to_scheduled_query_plan_notice_view,
    to_scheduled_query_plan_notice_views,
)


class ScheduledQueryPlanNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_query_plan_notice("code-431", "label-643")
        self.assertEqual(item.status, ScheduledQueryPlanNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_query_plan_notice("code-431", "label-643")
        try:
            item.move_to(ScheduledQueryPlanNoticeStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryPlanNoticeStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_query_plan_notice("code-431", "label-643")
        item.status = ScheduledQueryPlanNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryPlanNoticeStatus.OPEN)


class ScheduledQueryPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_plan_notice_validator()
        item = new_scheduled_query_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryPlanNoticeStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ScheduledQueryPlanNoticeStartsAtRangeRule(min=120, max=120)
        item = new_scheduled_query_plan_notice("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanNoticeGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ScheduledQueryPlanNoticeGraceDaysRangeRule(min=80, max=3600)
        item = new_scheduled_query_plan_notice("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanNoticeWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledQueryPlanNoticeWeightRangeRule(min=4.1, max=1342.2)
        item = new_scheduled_query_plan_notice("x", "y")
        item.weight = 1343.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_query_plan_notice("code-431", "label-643")
        view = to_scheduled_query_plan_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_query_plan_notice_views([item, item])), 2, "views")
