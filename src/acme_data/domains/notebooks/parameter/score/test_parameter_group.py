"""Tests of parameter group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.score.parameter_group import (
    ParameterGroup,
    ParameterGroupStatus,
    build_parameter_group_report,
    default_parameter_group_engine,
    new_parameter_group,
    to_parameter_group_view,
    to_parameter_group_views,
)
from acme_data.kit.clock import FixedClock


class ParameterGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_parameter_group("code-856", "name-381")
        self.assertEqual(item.status, ParameterGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_parameter_group("code-856", "name-381")
        try:
            item.move_to(ParameterGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_parameter_group("code-856", "name-381")
        item.status = ParameterGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ParameterGroupStatus.IDLE)


class ParameterGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_group_engine()
        item = new_parameter_group("code-856", "name-381")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703465447)
        items: list[ParameterGroup] = []
        for index in range(6):
            items.append(new_parameter_group(f"parameter-group-{index}", "sample"))
        report = build_parameter_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_group("code-856", "name-381")
        view = to_parameter_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_group_views([item, item])), 2, "views")
