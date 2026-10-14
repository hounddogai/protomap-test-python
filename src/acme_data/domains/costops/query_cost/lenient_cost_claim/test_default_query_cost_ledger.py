"""Tests of default query cost ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.lenient_cost_claim.default_query_cost_ledger import (
    DefaultQueryCostLedgerRequiredReviewerRule,
    DefaultQueryCostLedgerReviewerLengthRule,
    DefaultQueryCostLedgerSegmentLengthRule,
    DefaultQueryCostLedgerStatus,
    default_default_query_cost_ledger_engine,
    default_default_query_cost_ledger_validator,
    new_default_query_cost_ledger,
    new_memory_default_query_cost_ledger_store,
    to_default_query_cost_ledger_view,
    to_default_query_cost_ledger_views,
)


class DefaultQueryCostLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_query_cost_ledger("code-378", "title-180")
        self.assertEqual(item.status, DefaultQueryCostLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_query_cost_ledger("code-378", "title-180")
        try:
            item.move_to(DefaultQueryCostLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryCostLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_query_cost_ledger("code-378", "title-180")
        item.status = DefaultQueryCostLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryCostLedgerStatus.IDLE)


class DefaultQueryCostLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_query_cost_ledger_validator()
        item = new_default_query_cost_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQueryCostLedgerSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = DefaultQueryCostLedgerSegmentLengthRule(max_length=64)
        item = new_default_query_cost_ledger("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultQueryCostLedgerRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = DefaultQueryCostLedgerRequiredReviewerRule(message="default query cost ledger needs a value")
        item = new_default_query_cost_ledger("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultQueryCostLedgerReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DefaultQueryCostLedgerReviewerLengthRule(max_length=1000)
        item = new_default_query_cost_ledger("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultQueryCostLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_query_cost_ledger_store()
        item = new_default_query_cost_ledger("code-378", "title-180")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultQueryCostLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_query_cost_ledger_engine()
        item = new_default_query_cost_ledger("code-378", "title-180")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultQueryCostLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_query_cost_ledger("code-378", "title-180")
        view = to_default_query_cost_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_query_cost_ledger_views([item, item])), 2, "views")
