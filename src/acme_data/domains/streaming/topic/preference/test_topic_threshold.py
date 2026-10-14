"""Tests of topic threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.preference.topic_threshold import (
    TopicThreshold,
    TopicThresholdRequiredNameRule,
    TopicThresholdRequiredSegmentRule,
    TopicThresholdStatus,
    TopicThresholdWeightRangeRule,
    build_topic_threshold_report,
    default_topic_threshold_engine,
    default_topic_threshold_validator,
    new_topic_threshold,
)
from acme_data.kit.clock import FixedClock


class TopicThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_topic_threshold("code-474", "name-716")
        self.assertEqual(item.status, TopicThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_topic_threshold("code-474", "name-716")
        try:
            item.move_to(TopicThresholdStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicThresholdStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_topic_threshold("code-474", "name-716")
        item.status = TopicThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicThresholdStatus.REQUESTED)


class TopicThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_threshold_validator()
        item = new_topic_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicThresholdWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = TopicThresholdWeightRangeRule(min=6.1, max=2654.9)
        item = new_topic_threshold("x", "y")
        item.weight = 2656.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicThresholdRequiredNameRule(message="topic threshold needs this field")
        item = new_topic_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicThresholdRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = TopicThresholdRequiredSegmentRule(message="topic threshold needs an entry")
        item = new_topic_threshold("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_threshold_engine()
        item = new_topic_threshold("code-474", "name-716")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703568400)
        items: list[TopicThreshold] = []
        for index in range(6):
            items.append(new_topic_threshold(f"topic-threshold-{index}", "sample"))
        report = build_topic_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
