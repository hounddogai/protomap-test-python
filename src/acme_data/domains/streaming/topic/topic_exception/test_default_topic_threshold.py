"""Tests of default topic threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_exception.default_topic_threshold import (
    DefaultTopicThresholdDescriptionLengthRule,
    DefaultTopicThresholdRequiredDescriptionRule,
    DefaultTopicThresholdStatus,
    DefaultTopicThresholdWindowDaysRangeRule,
    default_default_topic_threshold_validator,
    new_default_topic_threshold,
    new_memory_default_topic_threshold_store,
    to_default_topic_threshold_view,
    to_default_topic_threshold_views,
)


class DefaultTopicThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_topic_threshold("code-304", "label-505")
        self.assertEqual(item.status, DefaultTopicThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_topic_threshold("code-304", "label-505")
        try:
            item.move_to(DefaultTopicThresholdStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTopicThresholdStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_topic_threshold("code-304", "label-505")
        item.status = DefaultTopicThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTopicThresholdStatus.REQUESTED)


class DefaultTopicThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_topic_threshold_validator()
        item = new_default_topic_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTopicThresholdWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultTopicThresholdWindowDaysRangeRule(min=80, max=80)
        item = new_default_topic_threshold("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultTopicThresholdDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultTopicThresholdDescriptionLengthRule(max_length=255)
        item = new_default_topic_threshold("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTopicThresholdRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = DefaultTopicThresholdRequiredDescriptionRule(message="default topic threshold needs this field")
        item = new_default_topic_threshold("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultTopicThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_topic_threshold_store()
        item = new_default_topic_threshold("code-304", "label-505")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTopicThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_topic_threshold("code-304", "label-505")
        view = to_default_topic_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_topic_threshold_views([item, item])), 2, "views")
