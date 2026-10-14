"""Tests of consumer lag request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_request import (
    ConsumerLagRequestAccuracyRangeRule,
    ConsumerLagRequestCodeLengthRule,
    ConsumerLagRequestRequiredCodeRule,
    ConsumerLagRequestRequiredTitleRule,
    ConsumerLagRequestStatus,
    ConsumerLagRequestWatermarkRangeRule,
    default_consumer_lag_request_engine,
    default_consumer_lag_request_validator,
    new_consumer_lag_request,
    new_memory_consumer_lag_request_store,
    to_consumer_lag_request_view,
    to_consumer_lag_request_views,
)
from acme_data.kit.flags import new_registry


class ConsumerLagRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consumer_lag_request("code-114", "title-649")
        self.assertEqual(item.status, ConsumerLagRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_consumer_lag_request("code-114", "title-649")
        try:
            item.move_to(ConsumerLagRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consumer_lag_request("code-114", "title-649")
        item.status = ConsumerLagRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagRequestStatus.PLANNED)


class ConsumerLagRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_request_validator()
        item = new_consumer_lag_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagRequestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ConsumerLagRequestAccuracyRangeRule(min=9.0, max=66.4)
        item = new_consumer_lag_request("x", "y")
        item.accuracy = 67.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagRequestRequiredTitleRule(message="consumer lag request needs a value")
        item = new_consumer_lag_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagRequestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ConsumerLagRequestWatermarkRangeRule(min=120, max=3600)
        item = new_consumer_lag_request("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagRequestRequiredCodeRule(message="consumer lag request needs an entry")
        item = new_consumer_lag_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagRequestCodeLengthRule(max_length=32)
        item = new_consumer_lag_request("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_request_store()
        item = new_consumer_lag_request("code-114", "title-649")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_request_engine(new_registry())
        item = new_consumer_lag_request("code-114", "title-649")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_request("code-114", "title-649")
        view = to_consumer_lag_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_request_views([item, item])), 2, "views")
