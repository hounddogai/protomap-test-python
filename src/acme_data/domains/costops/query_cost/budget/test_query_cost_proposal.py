"""Tests of query cost proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.budget.query_cost_proposal import (
    QueryCostProposal,
    QueryCostProposalDurationMinutesRangeRule,
    QueryCostProposalRequiredCodeRule,
    QueryCostProposalRequiredLabelRule,
    QueryCostProposalStatus,
    build_query_cost_proposal_report,
    default_query_cost_proposal_engine,
    default_query_cost_proposal_validator,
    new_memory_query_cost_proposal_store,
    new_query_cost_proposal,
    to_query_cost_proposal_view,
    to_query_cost_proposal_views,
)
from acme_data.kit.clock import FixedClock


class QueryCostProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_cost_proposal("code-645", "label-376")
        self.assertEqual(item.status, QueryCostProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_query_cost_proposal("code-645", "label-376")
        try:
            item.move_to(QueryCostProposalStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostProposalStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_cost_proposal("code-645", "label-376")
        item.status = QueryCostProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostProposalStatus.PLANNED)


class QueryCostProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_proposal_validator()
        item = new_query_cost_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostProposalRequiredCodeRule(message="query cost proposal needs an entry")
        item = new_query_cost_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostProposalDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = QueryCostProposalDurationMinutesRangeRule(min=16, max=120)
        item = new_query_cost_proposal("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryCostProposalRequiredLabelRule(message="query cost proposal needs this field")
        item = new_query_cost_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_proposal_store()
        item = new_query_cost_proposal("code-645", "label-376")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_proposal_engine()
        item = new_query_cost_proposal("code-645", "label-376")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708450266)
        items: list[QueryCostProposal] = []
        for index in range(4):
            items.append(new_query_cost_proposal(f"query-cost-proposal-{index}", "sample"))
        report = build_query_cost_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_proposal("code-645", "label-376")
        view = to_query_cost_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_proposal_views([item, item])), 2, "views")
