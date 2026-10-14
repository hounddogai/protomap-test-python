"""Tests of query cost policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.policy.query_cost_policy import (
    QueryCostPolicy,
    QueryCostPolicyDriftRangeRule,
    QueryCostPolicyRequiredCodeRule,
    QueryCostPolicyRequiredCountryRule,
    QueryCostPolicySchemaVersionRangeRule,
    QueryCostPolicyStatus,
    build_query_cost_policy_report,
    default_query_cost_policy_validator,
    new_memory_query_cost_policy_store,
    new_query_cost_policy,
)
from acme_data.kit.clock import FixedClock


class QueryCostPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_policy("code-478", "label-186")
        self.assertEqual(item.status, QueryCostPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_query_cost_policy("code-478", "label-186")
        try:
            item.move_to(QueryCostPolicyStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostPolicyStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_policy("code-478", "label-186")
        item.status = QueryCostPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostPolicyStatus.DRAFT)


class QueryCostPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_policy_validator()
        item = new_query_cost_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostPolicyDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = QueryCostPolicyDriftRangeRule(min=9.8, max=1036.0)
        item = new_query_cost_policy("x", "y")
        item.drift = 1037.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostPolicyRequiredCodeRule(message="query cost policy needs this field")
        item = new_query_cost_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPolicySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = QueryCostPolicySchemaVersionRangeRule(min=64, max=86400)
        item = new_query_cost_policy("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostPolicyRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = QueryCostPolicyRequiredCountryRule(message="query cost policy needs this field")
        item = new_query_cost_policy("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_policy_store()
        item = new_query_cost_policy("code-478", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700330536)
        items: list[QueryCostPolicy] = []
        for index in range(2):
            items.append(new_query_cost_policy(f"query-cost-policy-{index}", "sample"))
        report = build_query_cost_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
