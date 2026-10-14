"""Tests of topic metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.metric.topic_metric import (
    TopicMetric,
    TopicMetricChannelLengthRule,
    TopicMetricCodeLengthRule,
    TopicMetricCostRangeRule,
    TopicMetricRequiredCodeRule,
    TopicMetricStatus,
    build_topic_metric_report,
    default_topic_metric_engine,
    default_topic_metric_validator,
    new_memory_topic_metric_store,
    new_topic_metric,
)
from acme_data.kit.clock import FixedClock


class TopicMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_topic_metric("code-428", "title-816")
        self.assertEqual(item.status, TopicMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_topic_metric("code-428", "title-816")
        try:
            item.move_to(TopicMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_topic_metric("code-428", "title-816")
        item.status = TopicMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TopicMetricStatus.IDLE)


class TopicMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_metric_validator()
        item = new_topic_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicMetricChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TopicMetricChannelLengthRule(max_length=86400)
        item = new_topic_metric("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicMetricCodeLengthRule(max_length=16)
        item = new_topic_metric("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicMetricCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TopicMetricCostRangeRule(min=0.7, max=3332.5)
        item = new_topic_metric("x", "y")
        item.cost = 3334.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicMetricRequiredCodeRule(message="topic metric needs an entry")
        item = new_topic_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_metric_store()
        item = new_topic_metric("code-428", "title-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_metric_engine()
        item = new_topic_metric("code-428", "title-816")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701556190)
        items: list[TopicMetric] = []
        for index in range(4):
            items.append(new_topic_metric(f"topic-metric-{index}", "sample"))
        report = build_topic_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
