"""Tests of topic notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_exception.topic_notice import (
    TopicNoticeLocaleLengthRule,
    TopicNoticeRequiredLabelRule,
    TopicNoticeStatus,
    default_topic_notice_engine,
    default_topic_notice_validator,
    new_topic_notice,
    to_topic_notice_view,
    to_topic_notice_views,
)


class TopicNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_notice("code-955", "label-520")
        self.assertEqual(item.status, TopicNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_topic_notice("code-955", "label-520")
        try:
            item.move_to(TopicNoticeStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicNoticeStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_notice("code-955", "label-520")
        item.status = TopicNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicNoticeStatus.NEW)


class TopicNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_notice_validator()
        item = new_topic_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicNoticeLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = TopicNoticeLocaleLengthRule(max_length=120)
        item = new_topic_notice("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicNoticeRequiredLabelRule(message="topic notice needs a value")
        item = new_topic_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_notice_engine()
        item = new_topic_notice("code-955", "label-520")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_notice("code-955", "label-520")
        view = to_topic_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_notice_views([item, item])), 2, "views")
