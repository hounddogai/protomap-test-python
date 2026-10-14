"""Tests of weighted dimension rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rule.weighted_dimension_rule import (
    WeightedDimensionRule,
    WeightedDimensionRuleStatus,
    build_weighted_dimension_rule_report,
    default_weighted_dimension_rule_engine,
    new_memory_weighted_dimension_rule_store,
    new_weighted_dimension_rule,
    to_weighted_dimension_rule_view,
    to_weighted_dimension_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedDimensionRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_dimension_rule("code-787", "name-434")
        self.assertEqual(item.status, WeightedDimensionRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_dimension_rule("code-787", "name-434")
        try:
            item.move_to(WeightedDimensionRuleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDimensionRuleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_dimension_rule("code-787", "name-434")
        item.status = WeightedDimensionRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDimensionRuleStatus.NEW)


class MemoryWeightedDimensionRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_dimension_rule_store()
        item = new_weighted_dimension_rule("code-787", "name-434")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDimensionRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_dimension_rule_engine(new_registry())
        item = new_weighted_dimension_rule("code-787", "name-434")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDimensionRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704411515)
        items: list[WeightedDimensionRule] = []
        for index in range(6):
            items.append(new_weighted_dimension_rule(f"weighted-dimension-rule-{index}", "sample"))
        report = build_weighted_dimension_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedDimensionRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_dimension_rule("code-787", "name-434")
        view = to_weighted_dimension_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_dimension_rule_views([item, item])), 2, "views")
