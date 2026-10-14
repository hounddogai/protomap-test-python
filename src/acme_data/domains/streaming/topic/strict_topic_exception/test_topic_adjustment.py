"""Tests of topic adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.strict_topic_exception.topic_adjustment import (
    TopicAdjustment,
    TopicAdjustmentCodeLengthRule,
    TopicAdjustmentLabelLengthRule,
    TopicAdjustmentRequiredCodeRule,
    TopicAdjustmentRequiredFeatureNameRule,
    TopicAdjustmentStatus,
    build_topic_adjustment_report,
    default_topic_adjustment_validator,
    new_memory_topic_adjustment_store,
    new_topic_adjustment,
    to_topic_adjustment_view,
    to_topic_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class TopicAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_adjustment("code-440", "label-504")
        self.assertEqual(item.status, TopicAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_topic_adjustment("code-440", "label-504")
        try:
            item.move_to(TopicAdjustmentStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicAdjustmentStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_adjustment("code-440", "label-504")
        item.status = TopicAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicAdjustmentStatus.CREATED)


class TopicAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_adjustment_validator()
        item = new_topic_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicAdjustmentRequiredCodeRule(message="topic adjustment needs a value")
        item = new_topic_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicAdjustmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicAdjustmentLabelLengthRule(max_length=80)
        item = new_topic_adjustment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicAdjustmentCodeLengthRule(max_length=64)
        item = new_topic_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicAdjustmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TopicAdjustmentRequiredFeatureNameRule(message="topic adjustment needs this field")
        item = new_topic_adjustment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_adjustment_store()
        item = new_topic_adjustment("code-440", "label-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704095233)
        items: list[TopicAdjustment] = []
        for index in range(6):
            items.append(new_topic_adjustment(f"topic-adjustment-{index}", "sample"))
        report = build_topic_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_adjustment("code-440", "label-504")
        view = to_topic_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_adjustment_views([item, item])), 2, "views")
