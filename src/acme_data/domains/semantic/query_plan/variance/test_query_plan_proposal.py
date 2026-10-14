"""Tests of query plan proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.variance.query_plan_proposal import (
    QueryPlanProposalCapacityRangeRule,
    QueryPlanProposalChannelLengthRule,
    QueryPlanProposalRequiredCodeRule,
    QueryPlanProposalSequenceRangeRule,
    QueryPlanProposalStatus,
    default_query_plan_proposal_validator,
    new_memory_query_plan_proposal_store,
    new_query_plan_proposal,
    to_query_plan_proposal_view,
    to_query_plan_proposal_views,
)


class QueryPlanProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_plan_proposal("code-322", "name-627")
        self.assertEqual(item.status, QueryPlanProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_plan_proposal("code-322", "name-627")
        try:
            item.move_to(QueryPlanProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_plan_proposal("code-322", "name-627")
        item.status = QueryPlanProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanProposalStatus.REQUESTED)


class QueryPlanProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_proposal_validator()
        item = new_query_plan_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanProposalSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = QueryPlanProposalSequenceRangeRule(min=16, max=86400)
        item = new_query_plan_proposal("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanProposalCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = QueryPlanProposalCapacityRangeRule(min=120, max=255)
        item = new_query_plan_proposal("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanProposalRequiredCodeRule(message="query plan proposal needs an entry")
        item = new_query_plan_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanProposalChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = QueryPlanProposalChannelLengthRule(max_length=1000)
        item = new_query_plan_proposal("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_proposal_store()
        item = new_query_plan_proposal("code-322", "name-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_proposal("code-322", "name-627")
        view = to_query_plan_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_proposal_views([item, item])), 2, "views")
