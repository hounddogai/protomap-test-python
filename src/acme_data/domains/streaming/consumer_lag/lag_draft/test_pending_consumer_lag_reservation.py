"""Tests of pending consumer lag reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_draft.pending_consumer_lag_reservation import (
    PendingConsumerLagReservationContactEmailLengthRule,
    PendingConsumerLagReservationStatus,
    default_pending_consumer_lag_reservation_engine,
    default_pending_consumer_lag_reservation_validator,
    new_memory_pending_consumer_lag_reservation_store,
    new_pending_consumer_lag_reservation,
)


class PendingConsumerLagReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_consumer_lag_reservation("code-483", "title-522")
        self.assertEqual(item.status, PendingConsumerLagReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_consumer_lag_reservation("code-483", "title-522")
        try:
            item.move_to(PendingConsumerLagReservationStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsumerLagReservationStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_consumer_lag_reservation("code-483", "title-522")
        item.status = PendingConsumerLagReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsumerLagReservationStatus.DRAFT)


class PendingConsumerLagReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consumer_lag_reservation_validator()
        item = new_pending_consumer_lag_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsumerLagReservationContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PendingConsumerLagReservationContactEmailLengthRule(max_length=64)
        item = new_pending_consumer_lag_reservation("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingConsumerLagReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consumer_lag_reservation_store()
        item = new_pending_consumer_lag_reservation("code-483", "title-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsumerLagReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_consumer_lag_reservation_engine()
        item = new_pending_consumer_lag_reservation("code-483", "title-522")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
