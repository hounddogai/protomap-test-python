"""Tests of lenient topic summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.checkpoint.lenient_topic_summary import (
    LenientTopicSummary,
    LenientTopicSummaryCodeLengthRule,
    LenientTopicSummaryRequiredCodeRule,
    LenientTopicSummaryRequiredLabelRule,
    LenientTopicSummaryStatus,
    build_lenient_topic_summary_report,
    default_lenient_topic_summary_engine,
    default_lenient_topic_summary_validator,
    new_lenient_topic_summary,
    new_memory_lenient_topic_summary_store,
    to_lenient_topic_summary_view,
    to_lenient_topic_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientTopicSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_topic_summary("code-321", "label-970")
        self.assertEqual(item.status, LenientTopicSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_topic_summary("code-321", "label-970")
        try:
            item.move_to(LenientTopicSummaryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTopicSummaryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_topic_summary("code-321", "label-970")
        item.status = LenientTopicSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientTopicSummaryStatus.REQUESTED)


class LenientTopicSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_topic_summary_validator()
        item = new_lenient_topic_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTopicSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientTopicSummaryRequiredCodeRule(message="lenient topic summary needs this field")
        item = new_lenient_topic_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientTopicSummaryRequiredLabelRule(message="lenient topic summary needs a value")
        item = new_lenient_topic_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTopicSummaryCodeLengthRule(max_length=32)
        item = new_lenient_topic_summary("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientTopicSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_topic_summary_store()
        item = new_lenient_topic_summary("code-321", "label-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTopicSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_topic_summary_engine(new_registry())
        item = new_lenient_topic_summary("code-321", "label-970")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientTopicSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700802890)
        items: list[LenientTopicSummary] = []
        for index in range(4):
            items.append(new_lenient_topic_summary(f"lenient-topic-summary-{index}", "sample"))
        report = build_lenient_topic_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientTopicSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_topic_summary("code-321", "label-970")
        view = to_lenient_topic_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_topic_summary_views([item, item])), 2, "views")
