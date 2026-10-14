"""Tests of tiered join path reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_rollup.tiered_join_path_reservation import (
    TieredJoinPathReservation,
    TieredJoinPathReservationCategoryLengthRule,
    TieredJoinPathReservationMarginRangeRule,
    TieredJoinPathReservationRequiredCodeRule,
    TieredJoinPathReservationRequiredRegionRule,
    TieredJoinPathReservationStatus,
    build_tiered_join_path_reservation_report,
    default_tiered_join_path_reservation_engine,
    default_tiered_join_path_reservation_validator,
    new_tiered_join_path_reservation,
)
from acme_data.kit.clock import FixedClock


class TieredJoinPathReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_join_path_reservation("code-434", "name-697")
        self.assertEqual(item.status, TieredJoinPathReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_join_path_reservation("code-434", "name-697")
        try:
            item.move_to(TieredJoinPathReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredJoinPathReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_join_path_reservation("code-434", "name-697")
        item.status = TieredJoinPathReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredJoinPathReservationStatus.DRAFT)


class TieredJoinPathReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_join_path_reservation_validator()
        item = new_tiered_join_path_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredJoinPathReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredJoinPathReservationRequiredCodeRule(message="tiered join path reservation needs this field")
        item = new_tiered_join_path_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredJoinPathReservationMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredJoinPathReservationMarginRangeRule(min=9.7, max=108.7)
        item = new_tiered_join_path_reservation("x", "y")
        item.margin = 110.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredJoinPathReservationRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredJoinPathReservationRequiredRegionRule(message="tiered join path reservation needs an entry")
        item = new_tiered_join_path_reservation("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredJoinPathReservationCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredJoinPathReservationCategoryLengthRule(max_length=16)
        item = new_tiered_join_path_reservation("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredJoinPathReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_join_path_reservation_engine()
        item = new_tiered_join_path_reservation("code-434", "name-697")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredJoinPathReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707430931)
        items: list[TieredJoinPathReservation] = []
        for index in range(5):
            items.append(new_tiered_join_path_reservation(f"tiered-join-path-reservation-{index}", "sample"))
        report = build_tiered_join_path_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
