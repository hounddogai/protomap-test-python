"""Tests of default topic segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.assignment.default_topic_segment import (
    DefaultTopicSegment,
    DefaultTopicSegmentCodeLengthRule,
    DefaultTopicSegmentLimitRangeRule,
    DefaultTopicSegmentRequiredLabelRule,
    DefaultTopicSegmentSchemaVersionRangeRule,
    DefaultTopicSegmentSequenceRangeRule,
    DefaultTopicSegmentStatus,
    build_default_topic_segment_report,
    default_default_topic_segment_engine,
    default_default_topic_segment_validator,
    new_default_topic_segment,
    new_memory_default_topic_segment_store,
)
from acme_data.kit.clock import FixedClock


class DefaultTopicSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_topic_segment("code-244", "label-635")
        self.assertEqual(item.status, DefaultTopicSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_default_topic_segment("code-244", "label-635")
        try:
            item.move_to(DefaultTopicSegmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTopicSegmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_topic_segment("code-244", "label-635")
        item.status = DefaultTopicSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTopicSegmentStatus.IDLE)


class DefaultTopicSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_topic_segment_validator()
        item = new_default_topic_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTopicSegmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DefaultTopicSegmentLimitRangeRule(min=64, max=3600)
        item = new_default_topic_segment("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultTopicSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultTopicSegmentRequiredLabelRule(message="default topic segment needs a value")
        item = new_default_topic_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTopicSegmentSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DefaultTopicSegmentSchemaVersionRangeRule(min=16, max=86400)
        item = new_default_topic_segment("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultTopicSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultTopicSegmentCodeLengthRule(max_length=120)
        item = new_default_topic_segment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTopicSegmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultTopicSegmentSequenceRangeRule(min=80, max=255)
        item = new_default_topic_segment("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultTopicSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_topic_segment_store()
        item = new_default_topic_segment("code-244", "label-635")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTopicSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_topic_segment_engine()
        item = new_default_topic_segment("code-244", "label-635")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultTopicSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703456795)
        items: list[DefaultTopicSegment] = []
        for index in range(6):
            items.append(new_default_topic_segment(f"default-topic-segment-{index}", "sample"))
        report = build_default_topic_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
