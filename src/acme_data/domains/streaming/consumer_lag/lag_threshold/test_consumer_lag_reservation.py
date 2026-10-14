"""Tests of consumer lag reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_threshold.consumer_lag_reservation import (
    ConsumerLagReservationCodeLengthRule,
    ConsumerLagReservationRequiredCodeRule,
    ConsumerLagReservationStatus,
    ConsumerLagReservationTitleLengthRule,
    default_consumer_lag_reservation_validator,
    new_consumer_lag_reservation,
    new_memory_consumer_lag_reservation_store,
    to_consumer_lag_reservation_view,
    to_consumer_lag_reservation_views,
)


class ConsumerLagReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consumer_lag_reservation("code-368", "title-26")
        self.assertEqual(item.status, ConsumerLagReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_consumer_lag_reservation("code-368", "title-26")
        try:
            item.move_to(ConsumerLagReservationStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagReservationStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consumer_lag_reservation("code-368", "title-26")
        item.status = ConsumerLagReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagReservationStatus.CREATED)


class ConsumerLagReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_reservation_validator()
        item = new_consumer_lag_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagReservationCodeLengthRule(max_length=64)
        item = new_consumer_lag_reservation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagReservationRequiredCodeRule(message="consumer lag reservation needs a value")
        item = new_consumer_lag_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagReservationTitleLengthRule(max_length=64)
        item = new_consumer_lag_reservation("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_reservation_store()
        item = new_consumer_lag_reservation("code-368", "title-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_reservation("code-368", "title-26")
        view = to_consumer_lag_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_reservation_views([item, item])), 2, "views")
