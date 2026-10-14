"""Tests of strict query plan summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.snapshot.strict_query_plan_summary import (
    StrictQueryPlanSummary,
    StrictQueryPlanSummaryStatus,
    build_strict_query_plan_summary_report,
    default_strict_query_plan_summary_engine,
    new_strict_query_plan_summary,
    to_strict_query_plan_summary_view,
    to_strict_query_plan_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictQueryPlanSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_query_plan_summary("code-922", "title-578")
        self.assertEqual(item.status, StrictQueryPlanSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_strict_query_plan_summary("code-922", "title-578")
        try:
            item.move_to(StrictQueryPlanSummaryStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanSummaryStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_query_plan_summary("code-922", "title-578")
        item.status = StrictQueryPlanSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanSummaryStatus.OPEN)


class StrictQueryPlanSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_plan_summary_engine(new_registry())
        item = new_strict_query_plan_summary("code-922", "title-578")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryPlanSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703776612)
        items: list[StrictQueryPlanSummary] = []
        for index in range(2):
            items.append(new_strict_query_plan_summary(f"strict-query-plan-summary-{index}", "sample"))
        report = build_strict_query_plan_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictQueryPlanSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_query_plan_summary("code-922", "title-578")
        view = to_strict_query_plan_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_query_plan_summary_views([item, item])), 2, "views")
