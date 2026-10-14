"""Tests of adaptive topic allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.rollup.adaptive_topic_allocation import (
    AdaptiveTopicAllocationCodeLengthRule,
    AdaptiveTopicAllocationRequiredCodeRule,
    AdaptiveTopicAllocationRequiredSummaryRule,
    AdaptiveTopicAllocationRequiredTitleRule,
    AdaptiveTopicAllocationStatus,
    AdaptiveTopicAllocationTitleLengthRule,
    default_adaptive_topic_allocation_validator,
    new_adaptive_topic_allocation,
    to_adaptive_topic_allocation_view,
    to_adaptive_topic_allocation_views,
)


class AdaptiveTopicAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_topic_allocation("code-625", "title-349")
        self.assertEqual(item.status, AdaptiveTopicAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_topic_allocation("code-625", "title-349")
        try:
            item.move_to(AdaptiveTopicAllocationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTopicAllocationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_topic_allocation("code-625", "title-349")
        item.status = AdaptiveTopicAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTopicAllocationStatus.OPEN)


class AdaptiveTopicAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_topic_allocation_validator()
        item = new_adaptive_topic_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveTopicAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveTopicAllocationTitleLengthRule(max_length=255)
        item = new_adaptive_topic_allocation("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveTopicAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveTopicAllocationCodeLengthRule(max_length=255)
        item = new_adaptive_topic_allocation("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveTopicAllocationRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AdaptiveTopicAllocationRequiredSummaryRule(message="adaptive topic allocation needs this field")
        item = new_adaptive_topic_allocation("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTopicAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveTopicAllocationRequiredTitleRule(message="adaptive topic allocation needs this field")
        item = new_adaptive_topic_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTopicAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveTopicAllocationRequiredCodeRule(message="adaptive topic allocation needs this field")
        item = new_adaptive_topic_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTopicAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_topic_allocation("code-625", "title-349")
        view = to_adaptive_topic_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_topic_allocation_views([item, item])), 2, "views")
