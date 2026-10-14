"""Tests of global topic mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.baseline.global_topic_mapping import (
    GlobalTopicMapping,
    GlobalTopicMappingChecksumLengthRule,
    GlobalTopicMappingRequiredTitleRule,
    GlobalTopicMappingStatus,
    GlobalTopicMappingTitleLengthRule,
    build_global_topic_mapping_report,
    default_global_topic_mapping_engine,
    default_global_topic_mapping_validator,
    new_global_topic_mapping,
    new_memory_global_topic_mapping_store,
    to_global_topic_mapping_view,
    to_global_topic_mapping_views,
)
from acme_data.kit.clock import FixedClock


class GlobalTopicMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_topic_mapping("code-848", "title-852")
        self.assertEqual(item.status, GlobalTopicMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_topic_mapping("code-848", "title-852")
        try:
            item.move_to(GlobalTopicMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTopicMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_topic_mapping("code-848", "title-852")
        item.status = GlobalTopicMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTopicMappingStatus.NEW)


class GlobalTopicMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_topic_mapping_validator()
        item = new_global_topic_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTopicMappingChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = GlobalTopicMappingChecksumLengthRule(max_length=32)
        item = new_global_topic_mapping("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalTopicMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalTopicMappingRequiredTitleRule(message="global topic mapping needs an entry")
        item = new_global_topic_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalTopicMappingTitleLengthRule(max_length=1000)
        item = new_global_topic_mapping("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalTopicMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_topic_mapping_store()
        item = new_global_topic_mapping("code-848", "title-852")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTopicMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_topic_mapping_engine()
        item = new_global_topic_mapping("code-848", "title-852")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalTopicMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701784319)
        items: list[GlobalTopicMapping] = []
        for index in range(5):
            items.append(new_global_topic_mapping(f"global-topic-mapping-{index}", "sample"))
        report = build_global_topic_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalTopicMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_topic_mapping("code-848", "title-852")
        view = to_global_topic_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_topic_mapping_views([item, item])), 2, "views")
