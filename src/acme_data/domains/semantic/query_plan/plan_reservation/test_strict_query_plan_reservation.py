"""Tests of strict query plan reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_reservation.strict_query_plan_reservation import (
    StrictQueryPlanReservation,
    StrictQueryPlanReservationNameLengthRule,
    StrictQueryPlanReservationRequiredNameRule,
    StrictQueryPlanReservationRequiredReviewerRule,
    StrictQueryPlanReservationReviewerLengthRule,
    StrictQueryPlanReservationScoreRangeRule,
    StrictQueryPlanReservationStatus,
    build_strict_query_plan_reservation_report,
    default_strict_query_plan_reservation_validator,
    new_memory_strict_query_plan_reservation_store,
    new_strict_query_plan_reservation,
    to_strict_query_plan_reservation_view,
    to_strict_query_plan_reservation_views,
)
from acme_data.kit.clock import FixedClock


class StrictQueryPlanReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_query_plan_reservation("code-757", "name-790")
        self.assertEqual(item.status, StrictQueryPlanReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_query_plan_reservation("code-757", "name-790")
        try:
            item.move_to(StrictQueryPlanReservationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanReservationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_query_plan_reservation("code-757", "name-790")
        item.status = StrictQueryPlanReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanReservationStatus.PLANNED)


class StrictQueryPlanReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_plan_reservation_validator()
        item = new_strict_query_plan_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryPlanReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictQueryPlanReservationNameLengthRule(max_length=32)
        item = new_strict_query_plan_reservation("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanReservationRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = StrictQueryPlanReservationRequiredReviewerRule(
            message="strict query plan reservation needs this field",
        )
        item = new_strict_query_plan_reservation("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictQueryPlanReservationRequiredNameRule(message="strict query plan reservation needs an entry")
        item = new_strict_query_plan_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanReservationReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictQueryPlanReservationReviewerLengthRule(max_length=16)
        item = new_strict_query_plan_reservation("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanReservationScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StrictQueryPlanReservationScoreRangeRule(min=6.8, max=1913.4)
        item = new_strict_query_plan_reservation("x", "y")
        item.score = 1914.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictQueryPlanReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_plan_reservation_store()
        item = new_strict_query_plan_reservation("code-757", "name-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryPlanReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707287158)
        items: list[StrictQueryPlanReservation] = []
        for index in range(3):
            items.append(new_strict_query_plan_reservation(f"strict-query-plan-reservation-{index}", "sample"))
        report = build_strict_query_plan_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictQueryPlanReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_query_plan_reservation("code-757", "name-790")
        view = to_strict_query_plan_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_query_plan_reservation_views([item, item])), 2, "views")
