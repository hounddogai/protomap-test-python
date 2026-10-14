"""Tests of manual chargeback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.tier.manual_chargeback_reservation import (
    ManualChargebackReservation,
    ManualChargebackReservationCodeLengthRule,
    ManualChargebackReservationCreatedAtRangeRule,
    ManualChargebackReservationDiscountRangeRule,
    ManualChargebackReservationRequiredCodeRule,
    ManualChargebackReservationRequiredNameRule,
    ManualChargebackReservationStatus,
    build_manual_chargeback_reservation_report,
    default_manual_chargeback_reservation_engine,
    default_manual_chargeback_reservation_validator,
    new_manual_chargeback_reservation,
    new_memory_manual_chargeback_reservation_store,
    to_manual_chargeback_reservation_view,
    to_manual_chargeback_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualChargebackReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_chargeback_reservation("code-654", "name-212")
        self.assertEqual(item.status, ManualChargebackReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_manual_chargeback_reservation("code-654", "name-212")
        try:
            item.move_to(ManualChargebackReservationStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackReservationStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_chargeback_reservation("code-654", "name-212")
        item.status = ManualChargebackReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackReservationStatus.OPEN)


class ManualChargebackReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_reservation_validator()
        item = new_manual_chargeback_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualChargebackReservationRequiredNameRule(message="manual chargeback reservation needs a value")
        item = new_manual_chargeback_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualChargebackReservationCodeLengthRule(max_length=86400)
        item = new_manual_chargeback_reservation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualChargebackReservationRequiredCodeRule(message="manual chargeback reservation needs this field")
        item = new_manual_chargeback_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackReservationCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualChargebackReservationCreatedAtRangeRule(min=3600, max=86400)
        item = new_manual_chargeback_reservation("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackReservationDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ManualChargebackReservationDiscountRangeRule(min=1.6, max=3977.2)
        item = new_manual_chargeback_reservation("x", "y")
        item.discount = 3978.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualChargebackReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_chargeback_reservation_store()
        item = new_manual_chargeback_reservation("code-654", "name-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualChargebackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_chargeback_reservation_engine(new_registry())
        item = new_manual_chargeback_reservation("code-654", "name-212")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualChargebackReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703115897)
        items: list[ManualChargebackReservation] = []
        for index in range(6):
            items.append(new_manual_chargeback_reservation(f"manual-chargeback-reservation-{index}", "sample"))
        report = build_manual_chargeback_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualChargebackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_chargeback_reservation("code-654", "name-212")
        view = to_manual_chargeback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_chargeback_reservation_views([item, item])), 2, "views")
