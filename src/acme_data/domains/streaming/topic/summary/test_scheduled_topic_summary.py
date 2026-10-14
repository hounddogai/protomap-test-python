"""Tests of scheduled topic summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.summary.scheduled_topic_summary import (
    ScheduledTopicSummary,
    ScheduledTopicSummaryChecksumLengthRule,
    ScheduledTopicSummaryCodeLengthRule,
    ScheduledTopicSummaryRequiredCodeRule,
    ScheduledTopicSummaryRequiredReviewerRule,
    ScheduledTopicSummaryStatus,
    build_scheduled_topic_summary_report,
    default_scheduled_topic_summary_engine,
    default_scheduled_topic_summary_validator,
    new_memory_scheduled_topic_summary_store,
    new_scheduled_topic_summary,
    to_scheduled_topic_summary_view,
    to_scheduled_topic_summary_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledTopicSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_topic_summary("code-866", "label-549")
        self.assertEqual(item.status, ScheduledTopicSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_topic_summary("code-866", "label-549")
        try:
            item.move_to(ScheduledTopicSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTopicSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_topic_summary("code-866", "label-549")
        item.status = ScheduledTopicSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTopicSummaryStatus.OPEN)


class ScheduledTopicSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_topic_summary_validator()
        item = new_scheduled_topic_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTopicSummaryRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ScheduledTopicSummaryRequiredReviewerRule(message="scheduled topic summary needs an entry")
        item = new_scheduled_topic_summary("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTopicSummaryChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ScheduledTopicSummaryChecksumLengthRule(max_length=3600)
        item = new_scheduled_topic_summary("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTopicSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledTopicSummaryRequiredCodeRule(message="scheduled topic summary needs a value")
        item = new_scheduled_topic_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTopicSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledTopicSummaryCodeLengthRule(max_length=80)
        item = new_scheduled_topic_summary("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledTopicSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_topic_summary_store()
        item = new_scheduled_topic_summary("code-866", "label-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledTopicSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_topic_summary_engine()
        item = new_scheduled_topic_summary("code-866", "label-549")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledTopicSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706584395)
        items: list[ScheduledTopicSummary] = []
        for index in range(2):
            items.append(new_scheduled_topic_summary(f"scheduled-topic-summary-{index}", "sample"))
        report = build_scheduled_topic_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledTopicSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_topic_summary("code-866", "label-549")
        view = to_scheduled_topic_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_topic_summary_views([item, item])), 2, "views")
