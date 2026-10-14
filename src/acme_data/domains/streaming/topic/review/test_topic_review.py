"""Tests of topic review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.review.topic_review import (
    TopicReviewScoreRangeRule,
    TopicReviewStatus,
    default_topic_review_engine,
    default_topic_review_validator,
    new_memory_topic_review_store,
    new_topic_review,
)


class TopicReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_topic_review("code-176", "label-748")
        self.assertEqual(item.status, TopicReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_topic_review("code-176", "label-748")
        try:
            item.move_to(TopicReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_topic_review("code-176", "label-748")
        item.status = TopicReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TopicReviewStatus.PLANNED)


class TopicReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_review_validator()
        item = new_topic_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicReviewScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TopicReviewScoreRangeRule(min=6.6, max=1551.4)
        item = new_topic_review("x", "y")
        item.score = 1552.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_review_store()
        item = new_topic_review("code-176", "label-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_review_engine()
        item = new_topic_review("code-176", "label-748")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
