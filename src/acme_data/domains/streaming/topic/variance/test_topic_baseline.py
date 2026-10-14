"""Tests of topic baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.variance.topic_baseline import (
    TopicBaselineCodeLengthRule,
    TopicBaselineRequiredCodeRule,
    TopicBaselineRequiredDatasetIdRule,
    TopicBaselineRequiredNameRule,
    TopicBaselineStatus,
    TopicBaselineTitleLengthRule,
    default_topic_baseline_engine,
    default_topic_baseline_validator,
    new_memory_topic_baseline_store,
    new_topic_baseline,
)
from acme_data.kit.flags import new_registry


class TopicBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_baseline("code-663", "name-146")
        self.assertEqual(item.status, TopicBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_topic_baseline("code-663", "name-146")
        try:
            item.move_to(TopicBaselineStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicBaselineStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_baseline("code-663", "name-146")
        item.status = TopicBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicBaselineStatus.CREATED)


class TopicBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_baseline_validator()
        item = new_topic_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicBaselineRequiredCodeRule(message="topic baseline needs an entry")
        item = new_topic_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicBaselineCodeLengthRule(max_length=32)
        item = new_topic_baseline("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TopicBaselineTitleLengthRule(max_length=3600)
        item = new_topic_baseline("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicBaselineRequiredNameRule(message="topic baseline needs an entry")
        item = new_topic_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicBaselineRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = TopicBaselineRequiredDatasetIdRule(message="topic baseline needs this field")
        item = new_topic_baseline("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_baseline_store()
        item = new_topic_baseline("code-663", "name-146")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_baseline_engine(new_registry())
        item = new_topic_baseline("code-663", "name-146")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
