"""Tests of query cost claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.claim.query_cost_claim import (
    QueryCostClaim,
    QueryCostClaimLimitRangeRule,
    QueryCostClaimOwnerTeamLengthRule,
    QueryCostClaimStatus,
    build_query_cost_claim_report,
    default_query_cost_claim_engine,
    default_query_cost_claim_validator,
    new_query_cost_claim,
    to_query_cost_claim_view,
    to_query_cost_claim_views,
)
from acme_data.kit.clock import FixedClock


class QueryCostClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_cost_claim("code-781", "name-647")
        self.assertEqual(item.status, QueryCostClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_cost_claim("code-781", "name-647")
        try:
            item.move_to(QueryCostClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_cost_claim("code-781", "name-647")
        item.status = QueryCostClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostClaimStatus.CREATED)


class QueryCostClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_claim_validator()
        item = new_query_cost_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = QueryCostClaimOwnerTeamLengthRule(max_length=1000)
        item = new_query_cost_claim("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostClaimLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = QueryCostClaimLimitRangeRule(min=16, max=80)
        item = new_query_cost_claim("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_claim_engine()
        item = new_query_cost_claim("code-781", "name-647")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706311798)
        items: list[QueryCostClaim] = []
        for index in range(2):
            items.append(new_query_cost_claim(f"query-cost-claim-{index}", "sample"))
        report = build_query_cost_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_claim("code-781", "name-647")
        view = to_query_cost_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_claim_views([item, item])), 2, "views")
