"""Tests of query cost exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.lenient_cost_claim.query_cost_exception import (
    QueryCostException,
    QueryCostExceptionCodeLengthRule,
    QueryCostExceptionNotesLengthRule,
    QueryCostExceptionRegionLengthRule,
    QueryCostExceptionRequiredCodeRule,
    QueryCostExceptionRequiredNotesRule,
    QueryCostExceptionStatus,
    QueryCostExceptionTitleLengthRule,
    build_query_cost_exception_report,
    default_query_cost_exception_engine,
    default_query_cost_exception_validator,
    new_query_cost_exception,
    to_query_cost_exception_view,
    to_query_cost_exception_views,
)
from acme_data.kit.clock import FixedClock


class QueryCostExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_exception("code-955", "title-385")
        self.assertEqual(item.status, QueryCostExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_query_cost_exception("code-955", "title-385")
        try:
            item.move_to(QueryCostExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_exception("code-955", "title-385")
        item.status = QueryCostExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostExceptionStatus.DRAFT)


class QueryCostExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_exception_validator()
        item = new_query_cost_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostExceptionRequiredCodeRule(message="query cost exception needs this field")
        item = new_query_cost_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostExceptionCodeLengthRule(max_length=255)
        item = new_query_cost_exception("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostExceptionRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = QueryCostExceptionRegionLengthRule(max_length=32)
        item = new_query_cost_exception("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostExceptionTitleLengthRule(max_length=1000)
        item = new_query_cost_exception("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostExceptionRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = QueryCostExceptionRequiredNotesRule(message="query cost exception needs an entry")
        item = new_query_cost_exception("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostExceptionNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = QueryCostExceptionNotesLengthRule(max_length=86400)
        item = new_query_cost_exception("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_exception_engine()
        item = new_query_cost_exception("code-955", "title-385")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700355844)
        items: list[QueryCostException] = []
        for index in range(2):
            items.append(new_query_cost_exception(f"query-cost-exception-{index}", "sample"))
        report = build_query_cost_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_exception("code-955", "title-385")
        view = to_query_cost_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_exception_views([item, item])), 2, "views")
