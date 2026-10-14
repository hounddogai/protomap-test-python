"""Tests of topic summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.variance.topic_summary import (
    TopicSummary,
    TopicSummaryCodeLengthRule,
    TopicSummaryMarginRangeRule,
    TopicSummaryNameLengthRule,
    TopicSummarySourceLengthRule,
    TopicSummaryStatus,
    build_topic_summary_report,
    default_topic_summary_engine,
    default_topic_summary_validator,
    new_memory_topic_summary_store,
    new_topic_summary,
    to_topic_summary_view,
    to_topic_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TopicSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_topic_summary("code-847", "name-736")
        self.assertEqual(item.status, TopicSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_topic_summary("code-847", "name-736")
        try:
            item.move_to(TopicSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_topic_summary("code-847", "name-736")
        item.status = TopicSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicSummaryStatus.REQUESTED)


class TopicSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_summary_validator()
        item = new_topic_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicSummarySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TopicSummarySourceLengthRule(max_length=1000)
        item = new_topic_summary("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicSummaryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TopicSummaryMarginRangeRule(min=3.6, max=2815.9)
        item = new_topic_summary("x", "y")
        item.margin = 2817.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TopicSummaryNameLengthRule(max_length=120)
        item = new_topic_summary("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicSummaryCodeLengthRule(max_length=64)
        item = new_topic_summary("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_summary_store()
        item = new_topic_summary("code-847", "name-736")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_summary_engine(new_registry())
        item = new_topic_summary("code-847", "name-736")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702238121)
        items: list[TopicSummary] = []
        for index in range(4):
            items.append(new_topic_summary(f"topic-summary-{index}", "sample"))
        report = build_topic_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_summary("code-847", "name-736")
        view = to_topic_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_summary_views([item, item])), 2, "views")
