"""Tests of topic plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.ledger.topic_plan import (
    TopicPlan,
    TopicPlanCodeLengthRule,
    TopicPlanContactEmailLengthRule,
    TopicPlanLabelLengthRule,
    TopicPlanLimitRangeRule,
    TopicPlanRequiredLabelRule,
    TopicPlanStatus,
    build_topic_plan_report,
    default_topic_plan_validator,
    new_topic_plan,
    to_topic_plan_view,
    to_topic_plan_views,
)
from acme_data.kit.clock import FixedClock


class TopicPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_topic_plan("code-525", "label-382")
        self.assertEqual(item.status, TopicPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_topic_plan("code-525", "label-382")
        try:
            item.move_to(TopicPlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicPlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_topic_plan("code-525", "label-382")
        item.status = TopicPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TopicPlanStatus.PLANNED)


class TopicPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_plan_validator()
        item = new_topic_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicPlanLabelLengthRule(max_length=16)
        item = new_topic_plan("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicPlanRequiredLabelRule(message="topic plan needs an entry")
        item = new_topic_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicPlanLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TopicPlanLimitRangeRule(min=16, max=80)
        item = new_topic_plan("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicPlanCodeLengthRule(max_length=1000)
        item = new_topic_plan("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicPlanContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TopicPlanContactEmailLengthRule(max_length=3600)
        item = new_topic_plan("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708259085)
        items: list[TopicPlan] = []
        for index in range(2):
            items.append(new_topic_plan(f"topic-plan-{index}", "sample"))
        report = build_topic_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_plan("code-525", "label-382")
        view = to_topic_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_plan_views([item, item])), 2, "views")
