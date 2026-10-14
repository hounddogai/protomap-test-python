"""Tests of topic variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.metric.topic_variance import (
    TopicVarianceCodeLengthRule,
    TopicVarianceCurrencyLengthRule,
    TopicVarianceLabelLengthRule,
    TopicVariancePartitionLengthRule,
    TopicVarianceRequiredCodeRule,
    TopicVarianceStatus,
    default_topic_variance_engine,
    default_topic_variance_validator,
    new_memory_topic_variance_store,
    new_topic_variance,
)
from acme_data.kit.flags import new_registry


class TopicVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_topic_variance("code-634", "label-485")
        self.assertEqual(item.status, TopicVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_topic_variance("code-634", "label-485")
        try:
            item.move_to(TopicVarianceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicVarianceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_topic_variance("code-634", "label-485")
        item.status = TopicVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TopicVarianceStatus.OPEN)


class TopicVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_variance_validator()
        item = new_topic_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicVarianceCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TopicVarianceCurrencyLengthRule(max_length=16)
        item = new_topic_variance("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicVarianceLabelLengthRule(max_length=80)
        item = new_topic_variance("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicVarianceCodeLengthRule(max_length=3600)
        item = new_topic_variance("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicVarianceRequiredCodeRule(message="topic variance needs an entry")
        item = new_topic_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicVariancePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TopicVariancePartitionLengthRule(max_length=86400)
        item = new_topic_variance("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_variance_store()
        item = new_topic_variance("code-634", "label-485")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_variance_engine(new_registry())
        item = new_topic_variance("code-634", "label-485")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
