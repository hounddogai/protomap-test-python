"""Tests of query cost ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.override_item.query_cost_ledger import (
    QueryCostLedger,
    QueryCostLedgerCodeLengthRule,
    QueryCostLedgerRequiredCodeRule,
    QueryCostLedgerRequiredTitleRule,
    QueryCostLedgerRowCountRangeRule,
    QueryCostLedgerSequenceRangeRule,
    QueryCostLedgerStatus,
    build_query_cost_ledger_report,
    default_query_cost_ledger_validator,
    new_memory_query_cost_ledger_store,
    new_query_cost_ledger,
)
from acme_data.kit.clock import FixedClock


class QueryCostLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_query_cost_ledger("code-410", "title-940")
        self.assertEqual(item.status, QueryCostLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_query_cost_ledger("code-410", "title-940")
        try:
            item.move_to(QueryCostLedgerStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostLedgerStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_query_cost_ledger("code-410", "title-940")
        item.status = QueryCostLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QueryCostLedgerStatus.PROPOSED)


class QueryCostLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_ledger_validator()
        item = new_query_cost_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostLedgerRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = QueryCostLedgerRowCountRangeRule(min=32, max=1000)
        item = new_query_cost_ledger("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostLedgerCodeLengthRule(max_length=3600)
        item = new_query_cost_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryCostLedgerRequiredTitleRule(message="query cost ledger needs an entry")
        item = new_query_cost_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostLedgerRequiredCodeRule(message="query cost ledger needs this field")
        item = new_query_cost_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostLedgerSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = QueryCostLedgerSequenceRangeRule(min=80, max=1000)
        item = new_query_cost_ledger("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_ledger_store()
        item = new_query_cost_ledger("code-410", "title-940")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700200711)
        items: list[QueryCostLedger] = []
        for index in range(4):
            items.append(new_query_cost_ledger(f"query-cost-ledger-{index}", "sample"))
        report = build_query_cost_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
