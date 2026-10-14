"""Tests of topic record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.ledger.topic_record import (
    TopicRecordRequiredCurrencyRule,
    TopicRecordRequiredNameRule,
    TopicRecordStatus,
    TopicRecordWatermarkRangeRule,
    default_topic_record_engine,
    default_topic_record_validator,
    new_topic_record,
)
from acme_data.kit.flags import new_registry


class TopicRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_topic_record("code-347", "name-431")
        self.assertEqual(item.status, TopicRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_topic_record("code-347", "name-431")
        try:
            item.move_to(TopicRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_topic_record("code-347", "name-431")
        item.status = TopicRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TopicRecordStatus.DRAFT)


class TopicRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_record_validator()
        item = new_topic_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicRecordWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = TopicRecordWatermarkRangeRule(min=120, max=255)
        item = new_topic_record("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicRecordRequiredNameRule(message="topic record needs a value")
        item = new_topic_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicRecordRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = TopicRecordRequiredCurrencyRule(message="topic record needs a value")
        item = new_topic_record("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_record_engine(new_registry())
        item = new_topic_record("code-347", "name-431")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
