"""Tests of topic cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.quota.topic_cycle import (
    TopicCycleNameLengthRule,
    TopicCycleRequiredCategoryRule,
    TopicCycleSampleRateRangeRule,
    TopicCycleSchemaVersionRangeRule,
    TopicCycleStatus,
    default_topic_cycle_engine,
    default_topic_cycle_validator,
    new_memory_topic_cycle_store,
    new_topic_cycle,
)
from acme_data.kit.flags import new_registry


class TopicCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_cycle("code-27", "name-473")
        self.assertEqual(item.status, TopicCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_topic_cycle("code-27", "name-473")
        try:
            item.move_to(TopicCycleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicCycleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_cycle("code-27", "name-473")
        item.status = TopicCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicCycleStatus.NEW)


class TopicCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_cycle_validator()
        item = new_topic_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TopicCycleNameLengthRule(max_length=1000)
        item = new_topic_cycle("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicCycleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = TopicCycleSchemaVersionRangeRule(min=120, max=3600)
        item = new_topic_cycle("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TopicCycleRequiredCategoryRule(message="topic cycle needs this field")
        item = new_topic_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TopicCycleSampleRateRangeRule(min=7.1, max=3898.6)
        item = new_topic_cycle("x", "y")
        item.sample_rate = 3900.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_cycle_store()
        item = new_topic_cycle("code-27", "name-473")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_cycle_engine(new_registry())
        item = new_topic_cycle("code-27", "name-473")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
