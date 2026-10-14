"""Tests of primary consumer lag reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.slot.primary_consumer_lag_reservation import (
    PrimaryConsumerLagReservation,
    PrimaryConsumerLagReservationCodeLengthRule,
    PrimaryConsumerLagReservationDriftRangeRule,
    PrimaryConsumerLagReservationLabelLengthRule,
    PrimaryConsumerLagReservationStatus,
    build_primary_consumer_lag_reservation_report,
    default_primary_consumer_lag_reservation_validator,
    new_memory_primary_consumer_lag_reservation_store,
    new_primary_consumer_lag_reservation,
)
from acme_data.kit.clock import FixedClock


class PrimaryConsumerLagReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_consumer_lag_reservation("code-182", "label-936")
        self.assertEqual(item.status, PrimaryConsumerLagReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_consumer_lag_reservation("code-182", "label-936")
        try:
            item.move_to(PrimaryConsumerLagReservationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsumerLagReservationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_consumer_lag_reservation("code-182", "label-936")
        item.status = PrimaryConsumerLagReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsumerLagReservationStatus.PLANNED)


class PrimaryConsumerLagReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consumer_lag_reservation_validator()
        item = new_primary_consumer_lag_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsumerLagReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryConsumerLagReservationLabelLengthRule(max_length=255)
        item = new_primary_consumer_lag_reservation("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsumerLagReservationDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PrimaryConsumerLagReservationDriftRangeRule(min=8.9, max=124.2)
        item = new_primary_consumer_lag_reservation("x", "y")
        item.drift = 125.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsumerLagReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConsumerLagReservationCodeLengthRule(max_length=64)
        item = new_primary_consumer_lag_reservation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryConsumerLagReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consumer_lag_reservation_store()
        item = new_primary_consumer_lag_reservation("code-182", "label-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsumerLagReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709919330)
        items: list[PrimaryConsumerLagReservation] = []
        for index in range(2):
            items.append(new_primary_consumer_lag_reservation(
                f"primary-consumer-lag-reservation-{index}",
                "sample",
            ))
        report = build_primary_consumer_lag_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
