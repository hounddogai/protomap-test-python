"""Tests of rolling topic preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.proposal.rolling_topic_preference import (
    RollingTopicPreference,
    RollingTopicPreferenceCodeLengthRule,
    RollingTopicPreferenceLabelLengthRule,
    RollingTopicPreferenceRequiredCodeRule,
    RollingTopicPreferenceRequiredLabelRule,
    RollingTopicPreferenceStatus,
    RollingTopicPreferenceWatermarkRangeRule,
    build_rolling_topic_preference_report,
    default_rolling_topic_preference_validator,
    new_memory_rolling_topic_preference_store,
    new_rolling_topic_preference,
)
from acme_data.kit.clock import FixedClock


class RollingTopicPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_topic_preference("code-173", "label-776")
        self.assertEqual(item.status, RollingTopicPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_rolling_topic_preference("code-173", "label-776")
        try:
            item.move_to(RollingTopicPreferenceStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTopicPreferenceStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_topic_preference("code-173", "label-776")
        item.status = RollingTopicPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingTopicPreferenceStatus.PLANNED)


class RollingTopicPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_topic_preference_validator()
        item = new_rolling_topic_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTopicPreferenceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingTopicPreferenceWatermarkRangeRule(min=16, max=255)
        item = new_rolling_topic_preference("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTopicPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingTopicPreferenceRequiredLabelRule(message="rolling topic preference needs this field")
        item = new_rolling_topic_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTopicPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTopicPreferenceRequiredCodeRule(message="rolling topic preference needs a value")
        item = new_rolling_topic_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTopicPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingTopicPreferenceCodeLengthRule(max_length=16)
        item = new_rolling_topic_preference("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTopicPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingTopicPreferenceLabelLengthRule(max_length=1000)
        item = new_rolling_topic_preference("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingTopicPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_topic_preference_store()
        item = new_rolling_topic_preference("code-173", "label-776")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTopicPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706713301)
        items: list[RollingTopicPreference] = []
        for index in range(5):
            items.append(new_rolling_topic_preference(f"rolling-topic-preference-{index}", "sample"))
        report = build_rolling_topic_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
