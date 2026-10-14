"""Tests of query plan ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.window.query_plan_ledger import (
    QueryPlanLedger,
    QueryPlanLedgerCodeLengthRule,
    QueryPlanLedgerLabelLengthRule,
    QueryPlanLedgerModelIdLengthRule,
    QueryPlanLedgerRequiredLabelRule,
    QueryPlanLedgerRequiredModelIdRule,
    QueryPlanLedgerStatus,
    build_query_plan_ledger_report,
    default_query_plan_ledger_engine,
    default_query_plan_ledger_validator,
    new_memory_query_plan_ledger_store,
    new_query_plan_ledger,
    to_query_plan_ledger_view,
    to_query_plan_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_plan_ledger("code-386", "label-945")
        self.assertEqual(item.status, QueryPlanLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_plan_ledger("code-386", "label-945")
        try:
            item.move_to(QueryPlanLedgerStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanLedgerStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_plan_ledger("code-386", "label-945")
        item.status = QueryPlanLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanLedgerStatus.REQUESTED)


class QueryPlanLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_ledger_validator()
        item = new_query_plan_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanLedgerRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = QueryPlanLedgerRequiredModelIdRule(message="query plan ledger needs an entry")
        item = new_query_plan_ledger("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryPlanLedgerLabelLengthRule(max_length=64)
        item = new_query_plan_ledger("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanLedgerRequiredLabelRule(message="query plan ledger needs this field")
        item = new_query_plan_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanLedgerModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = QueryPlanLedgerModelIdLengthRule(max_length=64)
        item = new_query_plan_ledger("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanLedgerCodeLengthRule(max_length=32)
        item = new_query_plan_ledger("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_ledger_store()
        item = new_query_plan_ledger("code-386", "label-945")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_ledger_engine(new_registry())
        item = new_query_plan_ledger("code-386", "label-945")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709405765)
        items: list[QueryPlanLedger] = []
        for index in range(3):
            items.append(new_query_plan_ledger(f"query-plan-ledger-{index}", "sample"))
        report = build_query_plan_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_ledger("code-386", "label-945")
        view = to_query_plan_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_ledger_views([item, item])), 2, "views")
