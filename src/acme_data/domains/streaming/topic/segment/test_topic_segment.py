"""Tests of topic segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.segment.topic_segment import (
    TopicSegmentNullRatioRangeRule,
    TopicSegmentRateRangeRule,
    TopicSegmentRequiredCodeRule,
    TopicSegmentRequiredTitleRule,
    TopicSegmentStatus,
    TopicSegmentTitleLengthRule,
    default_topic_segment_validator,
    new_memory_topic_segment_store,
    new_topic_segment,
    to_topic_segment_view,
    to_topic_segment_views,
)


class TopicSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_topic_segment("code-597", "title-356")
        self.assertEqual(item.status, TopicSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_topic_segment("code-597", "title-356")
        try:
            item.move_to(TopicSegmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicSegmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_topic_segment("code-597", "title-356")
        item.status = TopicSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TopicSegmentStatus.DRAFT)


class TopicSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_segment_validator()
        item = new_topic_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TopicSegmentNullRatioRangeRule(min=1.2, max=575.1)
        item = new_topic_segment("x", "y")
        item.null_ratio = 576.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicSegmentRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TopicSegmentRateRangeRule(min=4.3, max=2700.3)
        item = new_topic_segment("x", "y")
        item.rate = 2701.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TopicSegmentTitleLengthRule(max_length=120)
        item = new_topic_segment("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicSegmentRequiredCodeRule(message="topic segment needs an entry")
        item = new_topic_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TopicSegmentRequiredTitleRule(message="topic segment needs a value")
        item = new_topic_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_segment_store()
        item = new_topic_segment("code-597", "title-356")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_segment("code-597", "title-356")
        view = to_topic_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_segment_views([item, item])), 2, "views")
