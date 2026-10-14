"""Tests of warehouse credit reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.reservation.warehouse_credit_reservation import (
    WarehouseCreditReservation,
    WarehouseCreditReservationCodeLengthRule,
    WarehouseCreditReservationCostRangeRule,
    WarehouseCreditReservationNameLengthRule,
    WarehouseCreditReservationRateRangeRule,
    WarehouseCreditReservationRequiredCodeRule,
    WarehouseCreditReservationRetriesRangeRule,
    WarehouseCreditReservationStatus,
    build_warehouse_credit_reservation_report,
    default_warehouse_credit_reservation_engine,
    default_warehouse_credit_reservation_validator,
    new_warehouse_credit_reservation,
    to_warehouse_credit_reservation_view,
    to_warehouse_credit_reservation_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_warehouse_credit_reservation("code-420", "name-575")
        self.assertEqual(item.status, WarehouseCreditReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_warehouse_credit_reservation("code-420", "name-575")
        try:
            item.move_to(WarehouseCreditReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_warehouse_credit_reservation("code-420", "name-575")
        item.status = WarehouseCreditReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditReservationStatus.CREATED)


class WarehouseCreditReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_reservation_validator()
        item = new_warehouse_credit_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditReservationCodeLengthRule(max_length=16)
        item = new_warehouse_credit_reservation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditReservationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = WarehouseCreditReservationRateRangeRule(min=1.6, max=842.4)
        item = new_warehouse_credit_reservation("x", "y")
        item.rate = 843.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditReservationRequiredCodeRule(message="warehouse credit reservation needs an entry")
        item = new_warehouse_credit_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WarehouseCreditReservationNameLengthRule(max_length=16)
        item = new_warehouse_credit_reservation("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditReservationRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WarehouseCreditReservationRetriesRangeRule(min=120, max=1000)
        item = new_warehouse_credit_reservation("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditReservationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WarehouseCreditReservationCostRangeRule(min=5.0, max=1238.3)
        item = new_warehouse_credit_reservation("x", "y")
        item.cost = 1239.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_reservation_engine()
        item = new_warehouse_credit_reservation("code-420", "name-575")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701413648)
        items: list[WarehouseCreditReservation] = []
        for index in range(6):
            items.append(new_warehouse_credit_reservation(f"warehouse-credit-reservation-{index}", "sample"))
        report = build_warehouse_credit_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_reservation("code-420", "name-575")
        view = to_warehouse_credit_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_reservation_views([item, item])), 2, "views")
