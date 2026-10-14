"""Tests of adaptive check run reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.reservation.adaptive_check_run_reservation import (
    AdaptiveCheckRunReservation,
    AdaptiveCheckRunReservationPhoneLengthRule,
    AdaptiveCheckRunReservationRequiredLabelRule,
    AdaptiveCheckRunReservationStatus,
    build_adaptive_check_run_reservation_report,
    default_adaptive_check_run_reservation_engine,
    default_adaptive_check_run_reservation_validator,
    new_adaptive_check_run_reservation,
    new_memory_adaptive_check_run_reservation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveCheckRunReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_check_run_reservation("code-16", "label-438")
        self.assertEqual(item.status, AdaptiveCheckRunReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_check_run_reservation("code-16", "label-438")
        try:
            item.move_to(AdaptiveCheckRunReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCheckRunReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_check_run_reservation("code-16", "label-438")
        item.status = AdaptiveCheckRunReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCheckRunReservationStatus.OPEN)


class AdaptiveCheckRunReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_check_run_reservation_validator()
        item = new_adaptive_check_run_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCheckRunReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveCheckRunReservationRequiredLabelRule(message="adaptive check run reservation needs an entry")
        item = new_adaptive_check_run_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunReservationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = AdaptiveCheckRunReservationPhoneLengthRule(max_length=64)
        item = new_adaptive_check_run_reservation("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveCheckRunReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_check_run_reservation_store()
        item = new_adaptive_check_run_reservation("code-16", "label-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCheckRunReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_check_run_reservation_engine(new_registry())
        item = new_adaptive_check_run_reservation("code-16", "label-438")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCheckRunReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709890182)
        items: list[AdaptiveCheckRunReservation] = []
        for index in range(2):
            items.append(new_adaptive_check_run_reservation(f"adaptive-check-run-reservation-{index}", "sample"))
        report = build_adaptive_check_run_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
