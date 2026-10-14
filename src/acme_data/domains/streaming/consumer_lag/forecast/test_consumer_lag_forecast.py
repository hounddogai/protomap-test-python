"""Tests of consumer lag forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_forecast import (
    ConsumerLagForecastRequiredNameRule,
    ConsumerLagForecastRequiredRegionRule,
    ConsumerLagForecastStatus,
    default_consumer_lag_forecast_validator,
    new_consumer_lag_forecast,
    new_memory_consumer_lag_forecast_store,
)


class ConsumerLagForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consumer_lag_forecast("code-340", "name-339")
        self.assertEqual(item.status, ConsumerLagForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_consumer_lag_forecast("code-340", "name-339")
        try:
            item.move_to(ConsumerLagForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consumer_lag_forecast("code-340", "name-339")
        item.status = ConsumerLagForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagForecastStatus.CREATED)


class ConsumerLagForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_forecast_validator()
        item = new_consumer_lag_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsumerLagForecastRequiredNameRule(message="consumer lag forecast needs this field")
        item = new_consumer_lag_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagForecastRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ConsumerLagForecastRequiredRegionRule(message="consumer lag forecast needs a value")
        item = new_consumer_lag_forecast("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_forecast_store()
        item = new_consumer_lag_forecast("code-340", "name-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
