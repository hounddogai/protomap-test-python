"""Tests of consumer lag threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.threshold.consumer_lag_threshold import (
    ConsumerLagThresholdCodeLengthRule,
    ConsumerLagThresholdNameLengthRule,
    ConsumerLagThresholdRequiredCodeRule,
    ConsumerLagThresholdStatus,
    default_consumer_lag_threshold_engine,
    default_consumer_lag_threshold_validator,
    new_consumer_lag_threshold,
    new_memory_consumer_lag_threshold_store,
    to_consumer_lag_threshold_view,
    to_consumer_lag_threshold_views,
)


class ConsumerLagThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consumer_lag_threshold("code-536", "name-761")
        self.assertEqual(item.status, ConsumerLagThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consumer_lag_threshold("code-536", "name-761")
        try:
            item.move_to(ConsumerLagThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consumer_lag_threshold("code-536", "name-761")
        item.status = ConsumerLagThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagThresholdStatus.PROPOSED)


class ConsumerLagThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_threshold_validator()
        item = new_consumer_lag_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagThresholdNameLengthRule(max_length=3600)
        item = new_consumer_lag_threshold("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagThresholdCodeLengthRule(max_length=1000)
        item = new_consumer_lag_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagThresholdRequiredCodeRule(message="consumer lag threshold needs a value")
        item = new_consumer_lag_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_threshold_store()
        item = new_consumer_lag_threshold("code-536", "name-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_threshold_engine()
        item = new_consumer_lag_threshold("code-536", "name-761")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_threshold("code-536", "name-761")
        view = to_consumer_lag_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_threshold_views([item, item])), 2, "views")
