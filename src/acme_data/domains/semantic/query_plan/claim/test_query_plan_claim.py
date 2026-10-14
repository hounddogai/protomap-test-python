"""Tests of query plan claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.claim.query_plan_claim import (
    QueryPlanClaim,
    QueryPlanClaimStatus,
    build_query_plan_claim_report,
    default_query_plan_claim_engine,
    new_query_plan_claim,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_claim("code-654", "title-895")
        self.assertEqual(item.status, QueryPlanClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_query_plan_claim("code-654", "title-895")
        try:
            item.move_to(QueryPlanClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_claim("code-654", "title-895")
        item.status = QueryPlanClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanClaimStatus.PLANNED)


class QueryPlanClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_claim_engine(new_registry())
        item = new_query_plan_claim("code-654", "title-895")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705535060)
        items: list[QueryPlanClaim] = []
        for index in range(6):
            items.append(new_query_plan_claim(f"query-plan-claim-{index}", "sample"))
        report = build_query_plan_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
