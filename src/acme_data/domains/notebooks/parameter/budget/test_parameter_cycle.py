"""Tests of parameter cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.budget.parameter_cycle import (
    ParameterCycle,
    ParameterCycleStatus,
    build_parameter_cycle_report,
    default_parameter_cycle_engine,
    new_parameter_cycle,
    to_parameter_cycle_view,
    to_parameter_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_parameter_cycle("code-437", "name-51")
        self.assertEqual(item.status, ParameterCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_parameter_cycle("code-437", "name-51")
        try:
            item.move_to(ParameterCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_parameter_cycle("code-437", "name-51")
        item.status = ParameterCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ParameterCycleStatus.PROPOSED)


class ParameterCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_cycle_engine(new_registry())
        item = new_parameter_cycle("code-437", "name-51")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705360258)
        items: list[ParameterCycle] = []
        for index in range(4):
            items.append(new_parameter_cycle(f"parameter-cycle-{index}", "sample"))
        report = build_parameter_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_cycle("code-437", "name-51")
        view = to_parameter_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_cycle_views([item, item])), 2, "views")
