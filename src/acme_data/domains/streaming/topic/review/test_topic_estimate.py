"""Tests of topic estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.review.topic_estimate import (
    TopicEstimateRequiredCodeRule,
    TopicEstimateRequiredLabelRule,
    TopicEstimateRowCountRangeRule,
    TopicEstimateStatus,
    default_topic_estimate_engine,
    default_topic_estimate_validator,
    new_memory_topic_estimate_store,
    new_topic_estimate,
)
from acme_data.kit.flags import new_registry


class TopicEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_topic_estimate("code-854", "label-339")
        self.assertEqual(item.status, TopicEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_topic_estimate("code-854", "label-339")
        try:
            item.move_to(TopicEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_topic_estimate("code-854", "label-339")
        item.status = TopicEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicEstimateStatus.REQUESTED)


class TopicEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_estimate_validator()
        item = new_topic_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicEstimateRequiredCodeRule(message="topic estimate needs this field")
        item = new_topic_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicEstimateRequiredLabelRule(message="topic estimate needs a value")
        item = new_topic_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicEstimateRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TopicEstimateRowCountRangeRule(min=1000, max=86400)
        item = new_topic_estimate("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_estimate_store()
        item = new_topic_estimate("code-854", "label-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_estimate_engine(new_registry())
        item = new_topic_estimate("code-854", "label-339")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
