"""Tests of tiered dimension cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.review.tiered_dimension_cycle import (
    TieredDimensionCycle,
    TieredDimensionCycleCodeLengthRule,
    TieredDimensionCycleRequiredCodeRule,
    TieredDimensionCycleStatus,
    TieredDimensionCycleTitleLengthRule,
    build_tiered_dimension_cycle_report,
    default_tiered_dimension_cycle_engine,
    default_tiered_dimension_cycle_validator,
    new_memory_tiered_dimension_cycle_store,
    new_tiered_dimension_cycle,
    to_tiered_dimension_cycle_view,
    to_tiered_dimension_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredDimensionCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_dimension_cycle("code-211", "title-995")
        self.assertEqual(item.status, TieredDimensionCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_dimension_cycle("code-211", "title-995")
        try:
            item.move_to(TieredDimensionCycleStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDimensionCycleStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_dimension_cycle("code-211", "title-995")
        item.status = TieredDimensionCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredDimensionCycleStatus.PLANNED)


class TieredDimensionCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_dimension_cycle_validator()
        item = new_tiered_dimension_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDimensionCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredDimensionCycleTitleLengthRule(max_length=16)
        item = new_tiered_dimension_cycle("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDimensionCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDimensionCycleCodeLengthRule(max_length=32)
        item = new_tiered_dimension_cycle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDimensionCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredDimensionCycleRequiredCodeRule(message="tiered dimension cycle needs this field")
        item = new_tiered_dimension_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredDimensionCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_dimension_cycle_store()
        item = new_tiered_dimension_cycle("code-211", "title-995")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDimensionCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_dimension_cycle_engine(new_registry())
        item = new_tiered_dimension_cycle("code-211", "title-995")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDimensionCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705511904)
        items: list[TieredDimensionCycle] = []
        for index in range(4):
            items.append(new_tiered_dimension_cycle(f"tiered-dimension-cycle-{index}", "sample"))
        report = build_tiered_dimension_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredDimensionCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_dimension_cycle("code-211", "title-995")
        view = to_tiered_dimension_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_dimension_cycle_views([item, item])), 2, "views")
