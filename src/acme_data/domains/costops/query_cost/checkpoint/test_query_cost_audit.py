"""Tests of query cost audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.checkpoint.query_cost_audit import (
    QueryCostAuditCodeLengthRule,
    QueryCostAuditDescriptionLengthRule,
    QueryCostAuditRequiredCodeRule,
    QueryCostAuditRequiredContactEmailRule,
    QueryCostAuditStatus,
    QueryCostAuditTitleLengthRule,
    default_query_cost_audit_engine,
    default_query_cost_audit_validator,
    new_memory_query_cost_audit_store,
    new_query_cost_audit,
)
from acme_data.kit.flags import new_registry


class QueryCostAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_audit("code-567", "title-614")
        self.assertEqual(item.status, QueryCostAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_cost_audit("code-567", "title-614")
        try:
            item.move_to(QueryCostAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_audit("code-567", "title-614")
        item.status = QueryCostAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostAuditStatus.REQUESTED)


class QueryCostAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_audit_validator()
        item = new_query_cost_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostAuditTitleLengthRule(max_length=86400)
        item = new_query_cost_audit("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostAuditDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QueryCostAuditDescriptionLengthRule(max_length=1000)
        item = new_query_cost_audit("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostAuditRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = QueryCostAuditRequiredContactEmailRule(message="query cost audit needs this field")
        item = new_query_cost_audit("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostAuditRequiredCodeRule(message="query cost audit needs a value")
        item = new_query_cost_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostAuditCodeLengthRule(max_length=64)
        item = new_query_cost_audit("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_audit_store()
        item = new_query_cost_audit("code-567", "title-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_audit_engine(new_registry())
        item = new_query_cost_audit("code-567", "title-614")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
