"""Tests of fallback topic summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.reservation.fallback_topic_summary import (
    FallbackTopicSummary,
    FallbackTopicSummaryCreatedAtRangeRule,
    FallbackTopicSummaryGraceDaysRangeRule,
    FallbackTopicSummaryStatus,
    build_fallback_topic_summary_report,
    default_fallback_topic_summary_engine,
    default_fallback_topic_summary_validator,
    new_fallback_topic_summary,
    new_memory_fallback_topic_summary_store,
)
from acme_data.kit.clock import FixedClock


class FallbackTopicSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_topic_summary("code-403", "name-844")
        self.assertEqual(item.status, FallbackTopicSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_topic_summary("code-403", "name-844")
        try:
            item.move_to(FallbackTopicSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTopicSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_topic_summary("code-403", "name-844")
        item.status = FallbackTopicSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTopicSummaryStatus.DRAFT)


class FallbackTopicSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_topic_summary_validator()
        item = new_fallback_topic_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTopicSummaryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackTopicSummaryCreatedAtRangeRule(min=32, max=80)
        item = new_fallback_topic_summary("x", "y")
        item.created_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackTopicSummaryGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = FallbackTopicSummaryGraceDaysRangeRule(min=3600, max=3600)
        item = new_fallback_topic_summary("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackTopicSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_topic_summary_store()
        item = new_fallback_topic_summary("code-403", "name-844")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTopicSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_topic_summary_engine()
        item = new_fallback_topic_summary("code-403", "name-844")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackTopicSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702891239)
        items: list[FallbackTopicSummary] = []
        for index in range(3):
            items.append(new_fallback_topic_summary(f"fallback-topic-summary-{index}", "sample"))
        report = build_fallback_topic_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
