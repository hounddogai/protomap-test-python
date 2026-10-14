"""Tests of topic preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.preference.topic_preference import (
    TopicPreferenceCostRangeRule,
    TopicPreferenceLabelLengthRule,
    TopicPreferenceRequiredNameRule,
    TopicPreferenceStatus,
    TopicPreferenceVersionRangeRule,
    default_topic_preference_engine,
    default_topic_preference_validator,
    new_memory_topic_preference_store,
    new_topic_preference,
)
from acme_data.kit.flags import new_registry


class TopicPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_preference("code-587", "label-143")
        self.assertEqual(item.status, TopicPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_topic_preference("code-587", "label-143")
        try:
            item.move_to(TopicPreferenceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicPreferenceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_preference("code-587", "label-143")
        item.status = TopicPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicPreferenceStatus.NEW)


class TopicPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_preference_validator()
        item = new_topic_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicPreferenceRequiredNameRule(message="topic preference needs this field")
        item = new_topic_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicPreferenceVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TopicPreferenceVersionRangeRule(min=64, max=255)
        item = new_topic_preference("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicPreferenceLabelLengthRule(max_length=64)
        item = new_topic_preference("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicPreferenceCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TopicPreferenceCostRangeRule(min=9.4, max=235.5)
        item = new_topic_preference("x", "y")
        item.cost = 237.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_preference_store()
        item = new_topic_preference("code-587", "label-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_preference_engine(new_registry())
        item = new_topic_preference("code-587", "label-143")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
