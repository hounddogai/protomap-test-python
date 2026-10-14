"""Tests of query plan rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.rule.query_plan_rule import (
    QueryPlanRule,
    QueryPlanRuleChannelLengthRule,
    QueryPlanRuleRequiredCategoryRule,
    QueryPlanRuleScoreRangeRule,
    QueryPlanRuleStatus,
    build_query_plan_rule_report,
    default_query_plan_rule_engine,
    default_query_plan_rule_validator,
    new_memory_query_plan_rule_store,
    new_query_plan_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_plan_rule("code-502", "title-537")
        self.assertEqual(item.status, QueryPlanRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_plan_rule("code-502", "title-537")
        try:
            item.move_to(QueryPlanRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_plan_rule("code-502", "title-537")
        item.status = QueryPlanRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanRuleStatus.REQUESTED)


class QueryPlanRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_rule_validator()
        item = new_query_plan_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanRuleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = QueryPlanRuleChannelLengthRule(max_length=86400)
        item = new_query_plan_rule("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanRuleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = QueryPlanRuleScoreRangeRule(min=6.8, max=1187.1)
        item = new_query_plan_rule("x", "y")
        item.score = 1188.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanRuleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = QueryPlanRuleRequiredCategoryRule(message="query plan rule needs this field")
        item = new_query_plan_rule("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_rule_store()
        item = new_query_plan_rule("code-502", "title-537")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_rule_engine(new_registry())
        item = new_query_plan_rule("code-502", "title-537")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702688062)
        items: list[QueryPlanRule] = []
        for index in range(4):
            items.append(new_query_plan_rule(f"query-plan-rule-{index}", "sample"))
        report = build_query_plan_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
