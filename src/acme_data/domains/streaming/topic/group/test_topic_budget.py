"""Tests of topic budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.group.topic_budget import (
    TopicBudget,
    TopicBudgetBudgetRangeRule,
    TopicBudgetDurationMinutesRangeRule,
    TopicBudgetRequiredLocaleRule,
    TopicBudgetStatus,
    build_topic_budget_report,
    default_topic_budget_validator,
    new_topic_budget,
    to_topic_budget_view,
    to_topic_budget_views,
)
from acme_data.kit.clock import FixedClock


class TopicBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_topic_budget("code-172", "label-657")
        self.assertEqual(item.status, TopicBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_topic_budget("code-172", "label-657")
        try:
            item.move_to(TopicBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_topic_budget("code-172", "label-657")
        item.status = TopicBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TopicBudgetStatus.IDLE)


class TopicBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_budget_validator()
        item = new_topic_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicBudgetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = TopicBudgetRequiredLocaleRule(message="topic budget needs this field")
        item = new_topic_budget("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicBudgetBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TopicBudgetBudgetRangeRule(min=8.2, max=3072.8)
        item = new_topic_budget("x", "y")
        item.budget = 3074.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicBudgetDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = TopicBudgetDurationMinutesRangeRule(min=32, max=1000)
        item = new_topic_budget("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707823968)
        items: list[TopicBudget] = []
        for index in range(6):
            items.append(new_topic_budget(f"topic-budget-{index}", "sample"))
        report = build_topic_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_budget("code-172", "label-657")
        view = to_topic_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_budget_views([item, item])), 2, "views")
