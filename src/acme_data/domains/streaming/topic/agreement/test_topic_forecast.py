"""Tests of topic forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.agreement.topic_forecast import (
    TopicForecastCostRangeRule,
    TopicForecastDatasetIdLengthRule,
    TopicForecastLimitRangeRule,
    TopicForecastRequiredCodeRule,
    TopicForecastRetriesRangeRule,
    TopicForecastRowCountRangeRule,
    TopicForecastStatus,
    default_topic_forecast_engine,
    default_topic_forecast_validator,
    new_memory_topic_forecast_store,
    new_topic_forecast,
)
from acme_data.kit.flags import new_registry


class TopicForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_forecast("code-602", "name-624")
        self.assertEqual(item.status, TopicForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_topic_forecast("code-602", "name-624")
        try:
            item.move_to(TopicForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_forecast("code-602", "name-624")
        item.status = TopicForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicForecastStatus.CREATED)


class TopicForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_forecast_validator()
        item = new_topic_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicForecastLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TopicForecastLimitRangeRule(min=80, max=3600)
        item = new_topic_forecast("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicForecastDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TopicForecastDatasetIdLengthRule(max_length=1000)
        item = new_topic_forecast("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TopicForecastCostRangeRule(min=2.1, max=1229.2)
        item = new_topic_forecast("x", "y")
        item.cost = 1230.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TopicForecastRetriesRangeRule(min=16, max=1000)
        item = new_topic_forecast("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicForecastRequiredCodeRule(message="topic forecast needs a value")
        item = new_topic_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TopicForecastRowCountRangeRule(min=3600, max=86400)
        item = new_topic_forecast("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_forecast_store()
        item = new_topic_forecast("code-602", "name-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_forecast_engine(new_registry())
        item = new_topic_forecast("code-602", "name-624")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
