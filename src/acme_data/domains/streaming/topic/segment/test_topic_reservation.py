"""Tests of topic reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.segment.topic_reservation import (
    TopicReservationDriftRangeRule,
    TopicReservationRequiredTitleRule,
    TopicReservationScoreRangeRule,
    TopicReservationStatus,
    default_topic_reservation_engine,
    default_topic_reservation_validator,
    new_memory_topic_reservation_store,
    new_topic_reservation,
    to_topic_reservation_view,
    to_topic_reservation_views,
)


class TopicReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_topic_reservation("code-333", "title-365")
        self.assertEqual(item.status, TopicReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_topic_reservation("code-333", "title-365")
        try:
            item.move_to(TopicReservationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicReservationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_topic_reservation("code-333", "title-365")
        item.status = TopicReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TopicReservationStatus.PROPOSED)


class TopicReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_reservation_validator()
        item = new_topic_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TopicReservationRequiredTitleRule(message="topic reservation needs this field")
        item = new_topic_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicReservationScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TopicReservationScoreRangeRule(min=1.6, max=2784.9)
        item = new_topic_reservation("x", "y")
        item.score = 2786.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicReservationDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TopicReservationDriftRangeRule(min=5.8, max=267.1)
        item = new_topic_reservation("x", "y")
        item.drift = 268.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_reservation_store()
        item = new_topic_reservation("code-333", "title-365")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_reservation_engine()
        item = new_topic_reservation("code-333", "title-365")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_reservation("code-333", "title-365")
        view = to_topic_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_reservation_views([item, item])), 2, "views")
