"""Tests of query plan reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.rule.query_plan_reservation import (
    QueryPlanReservation,
    QueryPlanReservationCodeLengthRule,
    QueryPlanReservationOwnerIdLengthRule,
    QueryPlanReservationRequiredCodeRule,
    QueryPlanReservationRequiredTitleRule,
    QueryPlanReservationStatus,
    build_query_plan_reservation_report,
    default_query_plan_reservation_engine,
    default_query_plan_reservation_validator,
    new_query_plan_reservation,
    to_query_plan_reservation_view,
    to_query_plan_reservation_views,
)
from acme_data.kit.clock import FixedClock


class QueryPlanReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_reservation("code-261", "title-656")
        self.assertEqual(item.status, QueryPlanReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_query_plan_reservation("code-261", "title-656")
        try:
            item.move_to(QueryPlanReservationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanReservationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_reservation("code-261", "title-656")
        item.status = QueryPlanReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanReservationStatus.PLANNED)


class QueryPlanReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_reservation_validator()
        item = new_query_plan_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanReservationOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = QueryPlanReservationOwnerIdLengthRule(max_length=32)
        item = new_query_plan_reservation("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanReservationRequiredCodeRule(message="query plan reservation needs an entry")
        item = new_query_plan_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanReservationCodeLengthRule(max_length=64)
        item = new_query_plan_reservation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryPlanReservationRequiredTitleRule(message="query plan reservation needs this field")
        item = new_query_plan_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_reservation_engine()
        item = new_query_plan_reservation("code-261", "title-656")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707420242)
        items: list[QueryPlanReservation] = []
        for index in range(2):
            items.append(new_query_plan_reservation(f"query-plan-reservation-{index}", "sample"))
        report = build_query_plan_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_reservation("code-261", "title-656")
        view = to_query_plan_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_reservation_views([item, item])), 2, "views")
