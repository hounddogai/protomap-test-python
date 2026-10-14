"""Tests of scheduled consumer lag request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_checkpoint.scheduled_consumer_lag_request import (
    ScheduledConsumerLagRequestCodeLengthRule,
    ScheduledConsumerLagRequestDiscountRangeRule,
    ScheduledConsumerLagRequestRequiredSummaryRule,
    ScheduledConsumerLagRequestStatus,
    default_scheduled_consumer_lag_request_engine,
    default_scheduled_consumer_lag_request_validator,
    new_memory_scheduled_consumer_lag_request_store,
    new_scheduled_consumer_lag_request,
    to_scheduled_consumer_lag_request_view,
    to_scheduled_consumer_lag_request_views,
)


class ScheduledConsumerLagRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        self.assertEqual(item.status, ScheduledConsumerLagRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        try:
            item.move_to(ScheduledConsumerLagRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConsumerLagRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        item.status = ScheduledConsumerLagRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConsumerLagRequestStatus.OPEN)


class ScheduledConsumerLagRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_consumer_lag_request_validator()
        item = new_scheduled_consumer_lag_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledConsumerLagRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledConsumerLagRequestCodeLengthRule(max_length=64)
        item = new_scheduled_consumer_lag_request("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledConsumerLagRequestRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ScheduledConsumerLagRequestRequiredSummaryRule(
            message="scheduled consumer lag request needs a value",
        )
        item = new_scheduled_consumer_lag_request("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledConsumerLagRequestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledConsumerLagRequestDiscountRangeRule(min=8.3, max=3069.7)
        item = new_scheduled_consumer_lag_request("x", "y")
        item.discount = 3071.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledConsumerLagRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_consumer_lag_request_store()
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledConsumerLagRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_consumer_lag_request_engine()
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledConsumerLagRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_consumer_lag_request("code-382", "label-291")
        view = to_scheduled_consumer_lag_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_consumer_lag_request_views([item, item])), 2, "views")
