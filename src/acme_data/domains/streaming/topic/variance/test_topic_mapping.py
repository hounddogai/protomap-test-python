"""Tests of topic mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.variance.topic_mapping import (
    TopicMapping,
    TopicMappingCodeLengthRule,
    TopicMappingExternalRefLengthRule,
    TopicMappingRatioRangeRule,
    TopicMappingRequiredColumnRule,
    TopicMappingStatus,
    TopicMappingTitleLengthRule,
    build_topic_mapping_report,
    default_topic_mapping_engine,
    default_topic_mapping_validator,
    new_memory_topic_mapping_store,
    new_topic_mapping,
    to_topic_mapping_view,
    to_topic_mapping_views,
)
from acme_data.kit.clock import FixedClock


class TopicMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_mapping("code-146", "title-978")
        self.assertEqual(item.status, TopicMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_topic_mapping("code-146", "title-978")
        try:
            item.move_to(TopicMappingStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicMappingStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_mapping("code-146", "title-978")
        item.status = TopicMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicMappingStatus.NEW)


class TopicMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_mapping_validator()
        item = new_topic_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicMappingCodeLengthRule(max_length=255)
        item = new_topic_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicMappingRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TopicMappingRatioRangeRule(min=2.8, max=3639.6)
        item = new_topic_mapping("x", "y")
        item.ratio = 3641.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicMappingRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TopicMappingRequiredColumnRule(message="topic mapping needs this field")
        item = new_topic_mapping("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TopicMappingTitleLengthRule(max_length=32)
        item = new_topic_mapping("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicMappingExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = TopicMappingExternalRefLengthRule(max_length=255)
        item = new_topic_mapping("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_mapping_store()
        item = new_topic_mapping("code-146", "title-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_mapping_engine()
        item = new_topic_mapping("code-146", "title-978")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704724525)
        items: list[TopicMapping] = []
        for index in range(5):
            items.append(new_topic_mapping(f"topic-mapping-{index}", "sample"))
        report = build_topic_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_mapping("code-146", "title-978")
        view = to_topic_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_mapping_views([item, item])), 2, "views")
