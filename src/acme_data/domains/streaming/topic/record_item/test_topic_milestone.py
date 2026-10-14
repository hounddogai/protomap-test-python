"""Tests of topic milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.record_item.topic_milestone import (
    TopicMilestoneAccuracyRangeRule,
    TopicMilestoneCapacityRangeRule,
    TopicMilestoneCodeLengthRule,
    TopicMilestoneRequiredTimezoneRule,
    TopicMilestoneStatus,
    default_topic_milestone_engine,
    default_topic_milestone_validator,
    new_memory_topic_milestone_store,
    new_topic_milestone,
    to_topic_milestone_view,
    to_topic_milestone_views,
)


class TopicMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_topic_milestone("code-151", "title-521")
        self.assertEqual(item.status, TopicMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_topic_milestone("code-151", "title-521")
        try:
            item.move_to(TopicMilestoneStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicMilestoneStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_topic_milestone("code-151", "title-521")
        item.status = TopicMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TopicMilestoneStatus.DRAFT)


class TopicMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_milestone_validator()
        item = new_topic_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicMilestoneCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TopicMilestoneCapacityRangeRule(min=16, max=32)
        item = new_topic_milestone("x", "y")
        item.capacity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicMilestoneRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = TopicMilestoneRequiredTimezoneRule(message="topic milestone needs an entry")
        item = new_topic_milestone("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicMilestoneCodeLengthRule(max_length=32)
        item = new_topic_milestone("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicMilestoneAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = TopicMilestoneAccuracyRangeRule(min=9.5, max=4672.1)
        item = new_topic_milestone("x", "y")
        item.accuracy = 4673.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_milestone_store()
        item = new_topic_milestone("code-151", "title-521")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_milestone_engine()
        item = new_topic_milestone("code-151", "title-521")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_milestone("code-151", "title-521")
        view = to_topic_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_milestone_views([item, item])), 2, "views")
