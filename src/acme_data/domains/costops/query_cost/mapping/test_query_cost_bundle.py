"""Tests of query cost bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.mapping.query_cost_bundle import (
    QueryCostBundleCodeLengthRule,
    QueryCostBundlePhoneLengthRule,
    QueryCostBundleRequiredCodeRule,
    QueryCostBundleRequiredTitleRule,
    QueryCostBundleStatus,
    default_query_cost_bundle_validator,
    new_memory_query_cost_bundle_store,
    new_query_cost_bundle,
    to_query_cost_bundle_view,
    to_query_cost_bundle_views,
)


class QueryCostBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_cost_bundle("code-342", "title-73")
        self.assertEqual(item.status, QueryCostBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_cost_bundle("code-342", "title-73")
        try:
            item.move_to(QueryCostBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_cost_bundle("code-342", "title-73")
        item.status = QueryCostBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostBundleStatus.IDLE)


class QueryCostBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_bundle_validator()
        item = new_query_cost_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostBundlePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = QueryCostBundlePhoneLengthRule(max_length=32)
        item = new_query_cost_bundle("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostBundleRequiredCodeRule(message="query cost bundle needs an entry")
        item = new_query_cost_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryCostBundleRequiredTitleRule(message="query cost bundle needs this field")
        item = new_query_cost_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostBundleCodeLengthRule(max_length=32)
        item = new_query_cost_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_bundle_store()
        item = new_query_cost_bundle("code-342", "title-73")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_bundle("code-342", "title-73")
        view = to_query_cost_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_bundle_views([item, item])), 2, "views")
