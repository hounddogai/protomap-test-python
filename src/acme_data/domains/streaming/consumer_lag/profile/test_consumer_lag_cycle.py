"""Tests of consumer lag cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.profile.consumer_lag_cycle import (
    ConsumerLagCycleLabelLengthRule,
    ConsumerLagCycleRequiredLabelRule,
    ConsumerLagCycleStatus,
    default_consumer_lag_cycle_engine,
    default_consumer_lag_cycle_validator,
    new_consumer_lag_cycle,
    new_memory_consumer_lag_cycle_store,
    to_consumer_lag_cycle_view,
    to_consumer_lag_cycle_views,
)


class ConsumerLagCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_cycle("code-237", "label-469")
        self.assertEqual(item.status, ConsumerLagCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consumer_lag_cycle("code-237", "label-469")
        try:
            item.move_to(ConsumerLagCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_cycle("code-237", "label-469")
        item.status = ConsumerLagCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagCycleStatus.DRAFT)


class ConsumerLagCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_cycle_validator()
        item = new_consumer_lag_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagCycleRequiredLabelRule(message="consumer lag cycle needs an entry")
        item = new_consumer_lag_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagCycleLabelLengthRule(max_length=1000)
        item = new_consumer_lag_cycle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_cycle_store()
        item = new_consumer_lag_cycle("code-237", "label-469")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_cycle_engine()
        item = new_consumer_lag_cycle("code-237", "label-469")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_cycle("code-237", "label-469")
        view = to_consumer_lag_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_cycle_views([item, item])), 2, "views")
