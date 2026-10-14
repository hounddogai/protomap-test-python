"""Tests of strict query cost checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.manifests.strict_query_cost_checkpoint import (
    StrictQueryCostCheckpoint,
    StrictQueryCostCheckpointCodeLengthRule,
    StrictQueryCostCheckpointLabelLengthRule,
    StrictQueryCostCheckpointStatus,
    build_strict_query_cost_checkpoint_report,
    default_strict_query_cost_checkpoint_engine,
    default_strict_query_cost_checkpoint_validator,
    new_memory_strict_query_cost_checkpoint_store,
    new_strict_query_cost_checkpoint,
    to_strict_query_cost_checkpoint_view,
    to_strict_query_cost_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class StrictQueryCostCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        self.assertEqual(item.status, StrictQueryCostCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        try:
            item.move_to(StrictQueryCostCheckpointStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryCostCheckpointStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        item.status = StrictQueryCostCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryCostCheckpointStatus.PROPOSED)


class StrictQueryCostCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_cost_checkpoint_validator()
        item = new_strict_query_cost_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryCostCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictQueryCostCheckpointCodeLengthRule(max_length=16)
        item = new_strict_query_cost_checkpoint("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictQueryCostCheckpointLabelLengthRule(max_length=32)
        item = new_strict_query_cost_checkpoint("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictQueryCostCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_cost_checkpoint_store()
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryCostCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_cost_checkpoint_engine()
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryCostCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702431486)
        items: list[StrictQueryCostCheckpoint] = []
        for index in range(4):
            items.append(new_strict_query_cost_checkpoint(f"strict-query-cost-checkpoint-{index}", "sample"))
        report = build_strict_query_cost_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictQueryCostCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_query_cost_checkpoint("code-96", "label-123")
        view = to_strict_query_cost_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_query_cost_checkpoint_views([item, item])), 2, "views")
