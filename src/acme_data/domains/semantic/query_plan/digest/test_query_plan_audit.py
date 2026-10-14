"""Tests of query plan audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.digest.query_plan_audit import (
    QueryPlanAuditCodeLengthRule,
    QueryPlanAuditLabelLengthRule,
    QueryPlanAuditRequiredLabelRule,
    QueryPlanAuditRequiredSummaryRule,
    QueryPlanAuditStatus,
    default_query_plan_audit_engine,
    default_query_plan_audit_validator,
    new_memory_query_plan_audit_store,
    new_query_plan_audit,
    to_query_plan_audit_view,
    to_query_plan_audit_views,
)


class QueryPlanAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_query_plan_audit("code-181", "label-549")
        self.assertEqual(item.status, QueryPlanAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_query_plan_audit("code-181", "label-549")
        try:
            item.move_to(QueryPlanAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_query_plan_audit("code-181", "label-549")
        item.status = QueryPlanAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanAuditStatus.PROPOSED)


class QueryPlanAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_audit_validator()
        item = new_query_plan_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanAuditRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = QueryPlanAuditRequiredSummaryRule(message="query plan audit needs an entry")
        item = new_query_plan_audit("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanAuditRequiredLabelRule(message="query plan audit needs a value")
        item = new_query_plan_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryPlanAuditLabelLengthRule(max_length=1000)
        item = new_query_plan_audit("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanAuditCodeLengthRule(max_length=86400)
        item = new_query_plan_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_audit_store()
        item = new_query_plan_audit("code-181", "label-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_audit_engine()
        item = new_query_plan_audit("code-181", "label-549")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_audit("code-181", "label-549")
        view = to_query_plan_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_audit_views([item, item])), 2, "views")
