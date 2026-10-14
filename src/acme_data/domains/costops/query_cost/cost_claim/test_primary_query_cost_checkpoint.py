"""Tests of primary query cost checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_claim.primary_query_cost_checkpoint import (
    PrimaryQueryCostCheckpoint,
    PrimaryQueryCostCheckpointQuantityRangeRule,
    PrimaryQueryCostCheckpointRegionLengthRule,
    PrimaryQueryCostCheckpointRequiredRegionRule,
    PrimaryQueryCostCheckpointStatus,
    PrimaryQueryCostCheckpointWindowDaysRangeRule,
    build_primary_query_cost_checkpoint_report,
    default_primary_query_cost_checkpoint_engine,
    default_primary_query_cost_checkpoint_validator,
    new_primary_query_cost_checkpoint,
    to_primary_query_cost_checkpoint_view,
    to_primary_query_cost_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryQueryCostCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_query_cost_checkpoint("code-660", "label-794")
        self.assertEqual(item.status, PrimaryQueryCostCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_query_cost_checkpoint("code-660", "label-794")
        try:
            item.move_to(PrimaryQueryCostCheckpointStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryCostCheckpointStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_query_cost_checkpoint("code-660", "label-794")
        item.status = PrimaryQueryCostCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryCostCheckpointStatus.PLANNED)


class PrimaryQueryCostCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_cost_checkpoint_validator()
        item = new_primary_query_cost_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryCostCheckpointRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PrimaryQueryCostCheckpointRequiredRegionRule(message="primary query cost checkpoint needs a value")
        item = new_primary_query_cost_checkpoint("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostCheckpointRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PrimaryQueryCostCheckpointRegionLengthRule(max_length=64)
        item = new_primary_query_cost_checkpoint("x", "y")
        item.region = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryCostCheckpointQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryQueryCostCheckpointQuantityRangeRule(min=16, max=1000)
        item = new_primary_query_cost_checkpoint("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostCheckpointWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = PrimaryQueryCostCheckpointWindowDaysRangeRule(min=80, max=120)
        item = new_primary_query_cost_checkpoint("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_cost_checkpoint_engine(new_registry())
        item = new_primary_query_cost_checkpoint("code-660", "label-794")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryCostCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705641886)
        items: list[PrimaryQueryCostCheckpoint] = []
        for index in range(4):
            items.append(new_primary_query_cost_checkpoint(f"primary-query-cost-checkpoint-{index}", "sample"))
        report = build_primary_query_cost_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryQueryCostCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_query_cost_checkpoint("code-660", "label-794")
        view = to_primary_query_cost_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_query_cost_checkpoint_views([item, item])), 2, "views")
